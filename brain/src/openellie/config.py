"""Settings, loaded from ~/.openellie/config.toml and environment overrides.

Security rule: the service binds to loopback only. Binding anywhere else needs an
explicit override (OPENELLIE_ALLOW_PUBLIC_BIND=1) and is refused otherwise.
"""

from __future__ import annotations

import ipaddress
import os
import re
import tomllib
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import urlsplit

DEFAULT_BASE_URL = "https://integrate.api.nvidia.com/v1"
DEFAULT_MODEL = "nvidia/nemotron-3.5-lightning-30b-a3b"
LOOPBACK_HOSTS = {"localhost"}


class ConfigError(Exception):
    pass


def state_dir() -> Path:
    return Path(os.environ.get("OPENELLIE_HOME", Path.home() / ".openellie"))


def ensure_state_dir(path: Path | None = None) -> Path:
    path = path or state_dir()
    path.mkdir(parents=True, exist_ok=True)
    path.chmod(0o700)
    return path


def _is_loopback(host: str) -> bool:
    if host in LOOPBACK_HOSTS:
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


@dataclass(frozen=True)
class Settings:
    host: str = "127.0.0.1"
    port: int = 8787
    base_url: str = DEFAULT_BASE_URL
    model: str = DEFAULT_MODEL
    request_timeout_s: float = 60.0
    max_retries: int = 2
    max_message_chars: int = 8000
    daily_request_limit: int = 500
    history_messages: int = 20
    auto_recall: bool = True
    recall_max: int = 3
    thinking: bool = False
    rate_limit_per_minute: int = 10
    audit_retention_days: int = 90
    memory_retention_days: int = 30
    # A private backup in ~/.openellie/backups once a day; the newest few are kept.
    auto_backup: bool = True
    # Mac control: apps, windows, settings, and files in these folders of your home.
    mac_tools_enabled: bool = True
    # Calendar and contacts through macOS (Ellie Helper.app, scripts/build-helper.sh).
    personal_data_enabled: bool = True
    mac_folders: tuple[str, ...] = ("Desktop", "Documents", "Downloads")
    backup_keep: int = 7
    heavy_model: str = "nvidia/nemotron-3.5-super-vl-120b-a12b"
    heavy_reasoning_effort: str = "low"
    max_attachment_bytes: int = 4_000_000
    max_text_attachment_chars: int = 20_000
    daily_heavy_limit: int = 50
    telegram_enabled: bool = True
    tools_enabled: bool = True
    code_tools_enabled: bool = True
    code_confirm: str = "always"  # or "when_tainted" to skip the prompt for plain requests
    sandbox_timeout_s: float = 10.0
    sandbox_max_output: int = 20_000
    sandbox_memory_mb: int = 512
    web_tools_enabled: bool = True
    search_url: str = ""  # address of your SearXNG server, for example http://127.0.0.1:8888
    search_max_results: int = 5
    max_tool_steps: int = 5
    max_tool_calls: int = 8
    max_tool_result_chars: int = 6000
    daily_tool_limit: int = 200
    confirm_timeout_s: float = 120.0
    web_fetch_max_bytes: int = 1_000_000
    stt_model: str = "nvidia/nemotron-3-nano-omni-30b-a3b-reasoning"
    max_voice_seconds: int = 120
    max_voice_bytes: int = 2_000_000
    spoken_replies: str = "auto"  # "auto" = answer a voice note with a voice note
    tts_voice: str = ""  # empty = the macOS system voice
    tts_max_chars: int = 800
    fallback_enabled: bool = True
    breaker_failures: int = 2
    breaker_cooldown_s: float = 60.0
    allowed_origins: tuple[str, ...] = field(default_factory=tuple)
    # The brain's HTTPS address for paired phones, e.g. https://mac.tail1234.ts.net
    # (from `tailscale serve`). Its host name is accepted by the Host check.
    public_url: str = ""
    # More Host names to accept besides localhost. Keep this short.
    allowed_hosts: tuple[str, ...] = field(default_factory=tuple)

    def validate(self) -> None:
        if not _is_loopback(self.host) and os.environ.get("OPENELLIE_ALLOW_PUBLIC_BIND") != "1":
            raise ConfigError(
                f"Refusing to bind to {self.host!r}. Only loopback is allowed. "
                "Set OPENELLIE_ALLOW_PUBLIC_BIND=1 to override (not recommended)."
            )
        if not self.base_url.startswith("https://"):
            raise ConfigError("base_url must use https://")
        if self.heavy_reasoning_effort not in ("none", "low", "high"):
            raise ConfigError("heavy_reasoning_effort must be none, low or high")
        if self.search_url:
            from .tools.search import check_search_url

            try:
                check_search_url(self.search_url)
            except ValueError as exc:
                raise ConfigError(str(exc)) from None
        if self.code_confirm not in ("always", "when_tainted"):
            raise ConfigError("code_confirm must be always or when_tainted")
        if self.spoken_replies not in ("auto", "always", "never"):
            raise ConfigError("spoken_replies must be auto, always or never")
        if not 1 <= self.backup_keep <= 100:
            raise ConfigError("backup_keep must be between 1 and 100")
        if not 1 <= self.port <= 65535:
            raise ConfigError("port must be between 1 and 65535")
        if self.public_url:
            parts = urlsplit(self.public_url)
            if parts.scheme != "https" or not parts.hostname or parts.path not in ("", "/"):
                raise ConfigError(
                    "public_url must be a plain https:// address, e.g. https://mac.tail1234.ts.net"
                )
        for folder in self.mac_folders:
            parts = folder.split("/")
            if (
                not folder
                or folder.startswith(("/", "~"))
                or any(not p or p.startswith(".") for p in parts)
                or parts[0] == "Library"
            ):
                raise ConfigError(
                    f"mac_folders: {folder!r} must be a folder inside your home, such as "
                    "Documents or Projects/work (not hidden, not Library)"
                )
        for host in self.allowed_hosts:
            if not _HOST_NAME.fullmatch(host):
                raise ConfigError(f"allowed_hosts: {host!r} is not a host name")

    def extra_hosts(self) -> set[str]:
        """Host names accepted besides localhost: allowed_hosts and public_url's host."""
        hosts = {h.lower() for h in self.allowed_hosts}
        if self.public_url:
            hosts.add((urlsplit(self.public_url).hostname or "").lower())
        return hosts - {""}


_HOST_NAME = re.compile(
    r"(?=.{1,253}$)[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?(?:\.[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?)*"
)
LIST_SETTINGS = ("allowed_origins", "allowed_hosts", "mac_folders")


def _check_type(key: str, value: object) -> None:
    """Each setting must have the type of its default, so a typo like port = "88" fails
    here with a clear message instead of crashing the brain later."""
    if key in LIST_SETTINGS:
        if not (isinstance(value, list) and all(isinstance(v, str) for v in value)):
            raise ConfigError(f"{key} must be a list of strings")
        return
    expected = type(Settings.__dataclass_fields__[key].default)
    ok = isinstance(value, expected)
    if expected is int and isinstance(value, bool):
        ok = False  # TOML true/false must not pass as a number
    if expected is float and isinstance(value, int) and not isinstance(value, bool):
        ok = True  # 10 is fine where 10.0 is expected
    if not ok:
        raise ConfigError(f"{key} must be a {expected.__name__}, not {type(value).__name__}")


def load_settings(path: Path | None = None) -> Settings:
    path = path or state_dir() / "config.toml"
    data: dict = {}
    if path.exists():
        try:
            with path.open("rb") as fh:
                data = tomllib.load(fh)
        except tomllib.TOMLDecodeError as exc:
            raise ConfigError(f"config.toml is not valid TOML: {exc}") from None
    known = set(Settings.__dataclass_fields__)
    unknown = set(data) - known
    if unknown:
        raise ConfigError(f"Unknown config keys: {sorted(unknown)}")
    for key, value in data.items():
        _check_type(key, value)
    for key in LIST_SETTINGS:
        if key in data:
            data[key] = tuple(data[key])
    settings = Settings(**data)
    settings.validate()
    return settings
