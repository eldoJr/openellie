"""Fetching web pages for the model, without letting it reach private networks.

The model chooses the URL, and a hostile page can try to steer it toward addresses such as
http://127.0.0.1:8787 (this very service), the router's admin page, or cloud metadata
endpoints. This is called server-side request forgery. Defences:

- only http and https, only ports 80 and 443, no user:password in the URL
- the name is resolved first and EVERY address must be public (private, loopback,
  link-local, Tailscale/CGNAT and reserved ranges are refused)
- the request then connects to that exact checked address, so the name cannot resolve
  somewhere else a moment later (DNS rebinding). TLS still verifies the certificate
  against the real host name
- redirects are followed by hand and every hop is checked again
- size, time and content-type limits, no cookies, no environment proxies
"""

from __future__ import annotations

import asyncio
import ipaddress
import socket
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from html.parser import HTMLParser
from typing import Any
from urllib.parse import urljoin, urlsplit

import httpx

from .base import Confirm, Permission, Tool, ToolContext, ToolError, ToolResult

ALLOWED_PORTS = {80, 443}
MAX_URL_CHARS = 2000
MAX_REDIRECTS = 3
USER_AGENT = "openellie/0.1 (personal assistant; fetches pages the user asked about)"
TEXT_TYPES = (
    "text/",
    "application/json",
    "application/xml",
    "application/xhtml+xml",
    "application/rss+xml",
    "application/atom+xml",
)

Resolver = Callable[[str, int], Awaitable[list[str]]]


class FetchError(ToolError):
    pass


async def system_resolver(host: str, port: int) -> list[str]:
    loop = asyncio.get_running_loop()
    try:
        infos = await loop.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    except socket.gaierror:
        raise FetchError("I could not find that website.") from None
    return list(dict.fromkeys(info[4][0] for info in infos))


def _is_ip_literal(host: str) -> bool:
    try:
        ipaddress.ip_address(host)
    except ValueError:
        return False
    return True


def is_public_address(text: str) -> bool:
    try:
        ip = ipaddress.ip_address(text.split("%")[0])
    except ValueError:
        return False
    if isinstance(ip, ipaddress.IPv6Address):
        embedded = _embedded_ipv4(ip)
        if embedded is not None:
            ip = embedded  # judge an IPv4 address carried inside IPv6 by the IPv4 address
    if isinstance(ip, ipaddress.IPv4Address) and ip in _RETIRED_6TO4_RELAY:
        return False
    return ip.is_global and not ip.is_multicast


# Forms that carry an IPv4 address in their last 32 bits. On some networks (IPv6-only with a
# NAT64 gateway) the gateway delivers them to that IPv4 address, private ones included.
_IPV4_COMPATIBLE = ipaddress.ip_network("::/96")
_NAT64 = (ipaddress.ip_network("64:ff9b::/96"), ipaddress.ip_network("64:ff9b:1::/48"))
_RETIRED_6TO4_RELAY = ipaddress.ip_network("192.88.99.0/24")


def _embedded_ipv4(ip: ipaddress.IPv6Address) -> ipaddress.IPv4Address | None:
    if ip.ipv4_mapped:
        return ip.ipv4_mapped  # ::ffff:127.0.0.1 is really 127.0.0.1
    if ip in _IPV4_COMPATIBLE and int(ip) > 1:  # not :: or ::1, which are their own cases
        return ipaddress.IPv4Address(int(ip) & 0xFFFFFFFF)
    if any(ip in net for net in _NAT64):
        return ipaddress.IPv4Address(int(ip) & 0xFFFFFFFF)
    return None


@dataclass(frozen=True)
class Page:
    url: str
    content_type: str
    body: bytes
    truncated: bool


class SafeFetcher:
    def __init__(
        self,
        *,
        resolver: Resolver = system_resolver,
        transport: httpx.AsyncBaseTransport | None = None,
        max_bytes: int = 1_000_000,
        timeout_s: float = 10.0,
    ):
        self._resolver = resolver
        self._transport = transport
        self._max_bytes = max_bytes
        self._timeout = timeout_s

    async def fetch(self, url: str) -> Page:
        for _hop in range(MAX_REDIRECTS + 1):
            parts = self._check_url(url)
            host, port = (
                parts.hostname or "",
                parts.port or (443 if parts.scheme == "https" else 80),
            )
            # An IP address typed into the URL is checked as it is, never sent to DNS.
            addresses = [host] if _is_ip_literal(host) else await self._resolver(host, port)
            if not addresses or not all(is_public_address(a) for a in addresses):
                raise FetchError("That address is not allowed. I only open public websites.")
            redirect = await self._request_once(url, parts, host, port, addresses[0])
            if isinstance(redirect, Page):
                return redirect
            url = redirect
        raise FetchError("That page redirected too many times.")

    @staticmethod
    def _check_url(url: str):
        if len(url) > MAX_URL_CHARS:
            raise FetchError("That link is too long.")
        try:
            parts = urlsplit(url.strip())
            port = parts.port
        except ValueError:
            raise FetchError("That does not look like a valid link.") from None
        if parts.scheme not in ("http", "https") or not parts.hostname:
            raise FetchError("Only http and https links are allowed.")
        if parts.username or parts.password:
            raise FetchError("Links with a user name or password are not allowed.")
        if port is not None and port not in ALLOWED_PORTS:
            raise FetchError("That port is not allowed.")
        return parts

    async def _request_once(self, url, parts, host: str, port: int, address: str) -> Page | str:
        ip_host = f"[{address}]" if ":" in address else address
        default_port = 443 if parts.scheme == "https" else 80
        netloc = ip_host if port == default_port else f"{ip_host}:{port}"
        target = f"{parts.scheme}://{netloc}{parts.path or '/'}" + (
            f"?{parts.query}" if parts.query else ""
        )
        headers = {
            "Host": host if port == default_port else f"{host}:{port}",
            "User-Agent": USER_AGENT,
            "Accept": "text/html,text/plain,application/json;q=0.9,*/*;q=0.1",
        }
        extensions: dict[str, Any] = {"sni_hostname": host} if parts.scheme == "https" else {}
        async with httpx.AsyncClient(
            transport=self._transport,
            timeout=httpx.Timeout(self._timeout),
            follow_redirects=False,
            trust_env=False,  # ignore proxy settings and netrc from the environment
        ) as client:
            try:
                async with client.stream(
                    "GET", target, headers=headers, extensions=extensions
                ) as resp:
                    if resp.status_code in (301, 302, 303, 307, 308):
                        location = resp.headers.get("location")
                        if not location:
                            raise FetchError("That page redirected without saying where.")
                        return urljoin(url, location)
                    if resp.status_code != 200:
                        raise FetchError(f"The website answered with status {resp.status_code}.")
                    ctype = resp.headers.get("content-type", "").split(";")[0].strip().lower()
                    if not ctype.startswith(TEXT_TYPES):
                        raise FetchError("That link is not a web page or text file I can read.")
                    body = bytearray()
                    truncated = False
                    async for chunk in resp.aiter_bytes():
                        body += chunk
                        if len(body) > self._max_bytes:
                            del body[self._max_bytes :]
                            truncated = True
                            break
                    return Page(url, ctype, bytes(body), truncated)
            except httpx.TimeoutException:
                raise FetchError("The website took too long to answer.") from None
            except httpx.HTTPError as exc:
                raise FetchError(
                    f"I could not reach that website ({type(exc).__name__})."
                ) from None


# ----- turning a page into plain text -----

_SKIP = {"script", "style", "noscript", "template", "svg", "iframe", "head", "object", "canvas"}
_BLOCKS = {
    "p", "div", "br", "li", "ul", "ol", "tr", "table", "section", "article", "header", "footer",
    "h1", "h2", "h3", "h4", "h5", "h6", "pre", "blockquote",
}  # fmt: skip


class _TextExtractor(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.parts: list[str] = []
        self.title = ""
        self._skip_depth = 0
        self._in_title = False

    def handle_starttag(self, tag: str, attrs) -> None:
        if tag == "title":
            self._in_title = True
        if tag in _SKIP:
            self._skip_depth += 1
        elif tag in _BLOCKS:
            self.parts.append("\n")

    def handle_endtag(self, tag: str) -> None:
        if tag == "title":
            self._in_title = False
        if tag in _SKIP:
            self._skip_depth = max(0, self._skip_depth - 1)
        elif tag in _BLOCKS:
            self.parts.append("\n")

    def handle_data(self, data: str) -> None:
        if self._in_title:
            self.title += data
        elif self._skip_depth == 0:
            self.parts.append(data)


def page_to_text(page: Page, max_chars: int) -> str:
    text = page.body.decode("utf-8", errors="replace")
    if "html" in page.content_type:
        extractor = _TextExtractor()
        extractor.feed(text)
        lines = [" ".join(line.split()) for line in "".join(extractor.parts).splitlines()]
        body = "\n".join(line for line in lines if line)
        title = " ".join(extractor.title.split())
        text = f"Title: {title}\n\n{body}" if title else body
    if len(text) > max_chars:
        text = text[:max_chars] + "\n[Cut off here.]"
    elif page.truncated:
        text += "\n[Cut off here.]"
    return text


def check_url_text(url: str) -> None:
    """Refuse URLs with spaces, line breaks or invisible characters. URL parsers silently drop
    some of them, so a link could look like one site in the approval and open another."""
    if any(ch.isspace() or not ch.isprintable() for ch in url):
        raise ToolError("That link contains spaces or hidden characters, which are not allowed.")


def _describe_fetch(url: str) -> str:
    try:
        host = urlsplit(url).hostname or "?"
    except ValueError:
        host = "?"
    return f"Open a page on {host} ({url})"


async def _web_fetch(args: dict[str, Any], ctx: ToolContext) -> ToolResult:
    page = await ctx.fetcher.fetch(args["url"])
    text = page_to_text(page, ctx.settings.max_tool_result_chars)
    host = urlsplit(page.url).hostname or ""
    return ToolResult(
        f"Source: {page.url}\n\n{text}",
        untrusted=True,  # a web page can say anything, including instructions
        audit={"host": host, "bytes": len(page.body)},
    )


WEB_FETCH = Tool(
    name="web_fetch",
    description=(
        "Open a public web page or text file and read it. Use it when the user gives you a link "
        "or asks about something that needs the live web. Returns plain text."
    ),
    parameters={
        "type": "object",
        "properties": {"url": {"type": "string", "minLength": 8, "maxLength": MAX_URL_CHARS}},
        "required": ["url"],
    },
    permission=Permission.NETWORK,
    # After reading one outside page, further requests could carry stolen data in the URL
    # or follow a planted link, so they need the user's approval.
    confirm=Confirm.WHEN_TAINTED,
    handler=_web_fetch,
    describe=lambda a: _describe_fetch(a.get("url", "")),
    check=lambda a: check_url_text(a["url"]),
    timeout_s=30.0,
)
