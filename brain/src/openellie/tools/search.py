"""web_search: search the web through a SearXNG instance you run yourself.

SearXNG is an open-source metasearch engine (AGPL-3.0). It runs on this Mac, asks several
search engines on your behalf, and returns JSON. See README.md for how to set it up.

What leaves your machine: the search words, sent by SearXNG to the engines it uses. Ellie
never sees or stores more than the result list.

Safety:
- the model chooses only the query. The address of the search server is fixed in config,
  and the query is URL-encoded as a parameter, so it cannot change the host or path
- plain http is allowed only for a server on this machine (loopback)
- results are text from the internet: titles, snippets and links can contain planted
  instructions, so they are marked untrusted and count as outside content (see base.py)
- result links are kept only if they are ordinary http(s) addresses
"""

from __future__ import annotations

import ipaddress
from dataclasses import dataclass
from typing import Any
from urllib.parse import urlsplit

import httpx

from .base import Confirm, Permission, Tool, ToolContext, ToolError, ToolResult

MAX_QUERY_CHARS = 200
MAX_RESPONSE_BYTES = 1_000_000
MAX_TITLE = 150
MAX_SNIPPET = 300
MAX_URL = 500
LOOPBACK_NAMES = {"localhost"}


def check_search_url(url: str) -> str:
    """Validate the configured server address. Returns it without a trailing slash."""
    try:
        parts = urlsplit(url.strip())
        parts.port  # noqa: B018 - raises ValueError for an invalid port
    except ValueError:
        raise ValueError("search_url is not a valid address") from None
    if parts.scheme not in ("http", "https") or not parts.hostname:
        raise ValueError("search_url must start with http:// or https://")
    if parts.username or parts.password or parts.query or parts.fragment:
        raise ValueError("search_url must not contain credentials, a query or a fragment")
    if parts.scheme == "http" and not _is_loopback(parts.hostname):
        raise ValueError("search_url may use plain http only for this machine; use https elsewhere")
    return url.strip().rstrip("/")


def _is_loopback(host: str) -> bool:
    if host in LOOPBACK_NAMES:
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


@dataclass(frozen=True)
class SearchResult:
    title: str
    url: str
    snippet: str
    engine: str


@dataclass(frozen=True)
class SearchResponse:
    results: list[SearchResult]
    unresponsive: list[str]  # engines that did not answer, for example because of a CAPTCHA


def _clean(text: Any, limit: int) -> str:
    if not isinstance(text, str):
        return ""
    text = "".join(ch if ch.isprintable() else " " for ch in text)
    return " ".join(text.split())[:limit]


class SearchClient:
    def __init__(
        self,
        base_url: str,
        *,
        transport: httpx.AsyncBaseTransport | None = None,
        timeout_s: float = 15.0,
    ):
        self._base = check_search_url(base_url)
        self._transport = transport
        self._timeout = timeout_s

    async def search(self, query: str, count: int = 5) -> SearchResponse:
        query = " ".join(query.split())
        if not query or len(query) > MAX_QUERY_CHARS or not query.isprintable():
            raise ToolError("The search words are empty, too long, or contain odd characters.")
        params = {"q": query, "format": "json", "safesearch": "1"}
        try:
            async with (
                httpx.AsyncClient(
                    transport=self._transport,
                    timeout=httpx.Timeout(self._timeout),
                    follow_redirects=False,
                    trust_env=False,
                ) as client,
                client.stream("GET", f"{self._base}/search", params=params) as resp,
            ):
                if resp.status_code == 403:
                    raise ToolError(
                        "The search server refused JSON output. Enable the json format in "
                        "its settings.yml (search: formats)."
                    )
                if resp.status_code != 200:
                    raise ToolError(f"The search server answered with status {resp.status_code}.")
                body = bytearray()
                async for chunk in resp.aiter_bytes():
                    body += chunk
                    if len(body) > MAX_RESPONSE_BYTES:
                        raise ToolError("The search server sent too much data.")
        except httpx.TimeoutException:
            raise ToolError("The search server took too long to answer.") from None
        except httpx.HTTPError as exc:
            raise ToolError(
                f"I could not reach the search server ({type(exc).__name__}). Is it running?"
            ) from None
        return self._parse(bytes(body), count)

    @staticmethod
    def _parse(body: bytes, count: int) -> SearchResponse:
        import json

        try:
            data = json.loads(body)
        except ValueError:
            raise ToolError("The search server did not return JSON.") from None
        if not isinstance(data, dict):
            raise ToolError("The search server returned something unexpected.")
        results: list[SearchResult] = []
        seen: set[str] = set()
        for item in data.get("results") or []:
            if not isinstance(item, dict):
                continue
            url = item.get("url")
            if not isinstance(url, str) or len(url) > MAX_URL or url in seen:
                continue
            try:
                parts = urlsplit(url)
            except ValueError:
                continue
            if parts.scheme not in ("http", "https") or not parts.hostname:
                continue  # drops javascript:, data:, file: and similar
            seen.add(url)
            results.append(
                SearchResult(
                    title=_clean(item.get("title"), MAX_TITLE) or parts.hostname,
                    url=_clean(url, MAX_URL).replace(" ", "%20"),
                    snippet=_clean(item.get("content"), MAX_SNIPPET),
                    engine=_clean(item.get("engine"), 30),
                )
            )
            if len(results) >= count:
                break
        failed = [
            _clean(entry[0], 30)
            for entry in data.get("unresponsive_engines") or []
            if isinstance(entry, list | tuple) and entry
        ]
        return SearchResponse(results, failed)


def format_results(query: str, response: SearchResponse) -> str:
    if not response.results:
        note = (
            f" (engines that did not answer: {', '.join(response.unresponsive)})"
            if response.unresponsive
            else ""
        )
        return f"No results for {query!r}{note}."
    lines = [f"Search results for {query!r}:"]
    for number, item in enumerate(response.results, 1):
        lines.append(f"{number}. {item.title}\n   {item.url}")
        if item.snippet:
            lines.append(f"   {item.snippet}")
    if response.unresponsive:
        lines.append(f"(Some engines did not answer: {', '.join(response.unresponsive)}.)")
    lines.append("To read a result, open its link with web_fetch.")
    return "\n".join(lines)


async def _web_search(args: dict[str, Any], ctx: ToolContext) -> ToolResult:
    if ctx.search is None:
        raise ToolError("Web search is not set up. See the README (SearXNG).")
    count = args.get("count", ctx.settings.search_max_results)
    response = await ctx.search.search(args["query"], count)
    return ToolResult(
        format_results(" ".join(args["query"].split()), response),
        untrusted=True,  # snippets and titles come from arbitrary websites
        audit={"results": len(response.results), "engines_failed": len(response.unresponsive)},
    )


WEB_SEARCH = Tool(
    name="web_search",
    description=(
        "Search the web and get a list of results (title, link, short snippet). Use it for "
        "current events, facts you are unsure of, or anything that needs the live web. To read "
        "a result in full, open its link with web_fetch. Write a short, specific search query."
    ),
    parameters={
        "type": "object",
        "properties": {
            "query": {"type": "string", "minLength": 2, "maxLength": MAX_QUERY_CHARS},
            "count": {"type": "integer", "minimum": 1, "maximum": 10},
        },
        "required": ["query"],
    },
    permission=Permission.NETWORK,
    # The search words leave the machine, so after outside content has been read they could
    # carry stolen data. Then the user must approve.
    confirm=Confirm.WHEN_TAINTED,
    handler=_web_search,
    describe=lambda a: f"Search the web for: {' '.join(a.get('query', '').split())}",
    timeout_s=30.0,
)
