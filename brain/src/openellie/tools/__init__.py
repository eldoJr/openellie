"""Tools Ellie can use. See base.py for how permissions and confirmation work."""

from __future__ import annotations

from ..config import Settings
from .base import Confirm, Permission, Tool, ToolContext, ToolError, ToolResult
from .basic import CALCULATE, GET_CURRENT_TIME, REMEMBER
from .code import make_run_python
from .files import LIST_FILES, READ_FILE, WRITE_FILE
from .mac import MacControl, make_mac_tools
from .pim import PimHelper, make_pim_tools
from .recall import SEARCH_MEMORY
from .reminders import CANCEL_REMINDER, LIST_REMINDERS, SET_REMINDER
from .search import WEB_SEARCH
from .web import WEB_FETCH

__all__ = [
    "Confirm",
    "Permission",
    "Tool",
    "ToolContext",
    "ToolError",
    "ToolRegistry",
    "ToolResult",
    "default_registry",
]


class ToolRegistry:
    def __init__(self, tools: list[Tool]):
        self._tools = {tool.name: tool for tool in tools}

    def get(self, name: str) -> Tool | None:
        return self._tools.get(name)

    def names(self) -> list[str]:
        return sorted(self._tools)

    def specs(self) -> list[dict]:
        """Definitions sent to the model."""
        return [tool.spec() for tool in self._tools.values()]


def default_registry(
    settings: Settings,
    sandbox: object | None = None,
    search: object | None = None,
    *,
    reminders: bool = True,
    mac: MacControl | None = None,
    pim: PimHelper | None = None,
) -> ToolRegistry:
    """`reminders=False` leaves out the reminder tools, for channels that cannot deliver them
    (reminders arrive as Telegram messages)."""
    tools = [GET_CURRENT_TIME, CALCULATE]
    if reminders:
        tools += [SET_REMINDER, LIST_REMINDERS, CANCEL_REMINDER]
    tools += [
        LIST_FILES,
        READ_FILE,
        WRITE_FILE,
        REMEMBER,
        SEARCH_MEMORY,
    ]
    if settings.web_tools_enabled:
        tools.append(WEB_FETCH)
    if search is not None and settings.web_tools_enabled:
        tools.append(WEB_SEARCH)
    if sandbox is not None and settings.code_tools_enabled:
        tools.append(make_run_python(Confirm(settings.code_confirm)))
    if mac is not None and settings.mac_tools_enabled:
        tools += make_mac_tools(mac)
    if pim is not None and settings.personal_data_enabled:
        tools += make_pim_tools(pim)
    return ToolRegistry(tools)
