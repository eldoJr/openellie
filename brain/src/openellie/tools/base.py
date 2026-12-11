"""Core types for tools.

A tool is a small, typed function the model may ask Ellie to run. Each tool declares:

- `permission`: what kind of effect it has (read, network, write, exec)
- `confirm`: when the user must approve a call first
    NEVER          run without asking
    WHEN_TAINTED   run freely, but ask once the turn has read content from outside
    ALWAYS         always ask

"Tainted" means an earlier tool in this turn returned untrusted content (a web page, a file).
Such content can contain hidden instructions, so after it enters the conversation, tools that
change things or reach the network need the user's approval. That breaks the usual
prompt-injection chain of read hostile page, then act on it.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from datetime import datetime
from enum import StrEnum
from pathlib import Path
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from ..config import Settings
    from ..memory import Memory
    from ..sandbox import Sandbox
    from .reminders import ReminderStore
    from .search import SearchClient
    from .web import SafeFetcher


class Permission(StrEnum):
    READ = "read"  # reads local state
    NETWORK = "network"  # talks to the internet
    WRITE = "write"  # changes something
    EXEC = "exec"  # runs code (no such tool yet)


class Confirm(StrEnum):
    NEVER = "never"
    WHEN_TAINTED = "when_tainted"
    ALWAYS = "always"


class ToolError(Exception):
    """A problem the model and the user may be told about. The message must be safe to show."""


@dataclass(frozen=True)
class ToolResult:
    text: str
    untrusted: bool = False  # content from outside: the model must treat it as data only
    audit: dict[str, int | str | bool] = field(default_factory=dict)  # safe details for the log


@dataclass
class ToolContext:
    user_id: int
    chat_id: int
    settings: Settings
    memory: Memory
    reminders: ReminderStore
    workspace: Path
    fetcher: SafeFetcher
    now: Callable[[], datetime]
    sandbox: Sandbox | None = None
    search: SearchClient | None = None


Handler = Callable[[dict[str, Any], ToolContext], Awaitable[ToolResult]]


@dataclass(frozen=True)
class Tool:
    name: str
    description: str
    parameters: dict[str, Any]  # JSON schema, checked by schema.validate_args
    permission: Permission
    confirm: Confirm
    handler: Handler
    describe: Callable[[dict[str, Any]], str]  # one plain sentence shown when asking approval
    detail: Callable[[dict[str, Any]], str] | None = None  # full text shown under it (code)
    timeout_s: float = 20.0
    # Extra argument check that runs BEFORE the user is asked to approve. Raises ToolError.
    check: Callable[[dict[str, Any]], None] | None = None

    def spec(self) -> dict[str, Any]:
        """The definition sent to the model (OpenAI function-calling format)."""
        return {
            "type": "function",
            "function": {
                "name": self.name,
                "description": self.description,
                "parameters": self.parameters,
            },
        }
