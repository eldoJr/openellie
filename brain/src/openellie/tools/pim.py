"""Calendar and contacts, read from macOS (which syncs your Google account).

Ellie never holds a Google password or token. macOS keeps the account in System Settings
> Internet Accounts, and "Ellie Helper.app" (mac/EllieHelper, built by
scripts/build-helper.sh) reads the local copy through Apple's EventKit and Contacts
frameworks, with macOS's own permission prompts naming "Ellie Helper".

The helper runs as its own app through `open -W`, so macOS attributes the permission to
it, not to Python. It answers with JSON in a private temporary file.

Approvals: reading never asks, but event and contact details count as outside content
(invites and shared contacts come from other people). Adding an event always asks.
"""

from __future__ import annotations

import asyncio
import json
import secrets
import shutil
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from pathlib import Path
from typing import Any

from .base import Confirm, Permission, Tool, ToolContext, ToolError, ToolResult

HELPER_NAME = "Ellie Helper.app"
# The first call can wait for the owner to answer macOS's permission prompt.
TIMEOUT_S = 120
MAX_DAYS = 62
MAX_OUTPUT_BYTES = 2_000_000


@dataclass
class PimHelper:
    app: Path
    work_dir: Path

    @classmethod
    def find(cls, state: Path) -> PimHelper | None:
        app = state / "helper" / HELPER_NAME
        if not (app / "Contents" / "MacOS").is_dir():
            return None
        work = state / "helper" / "io"
        work.mkdir(mode=0o700, exist_ok=True)
        work.chmod(0o700)
        return cls(app, work)

    async def call(self, command: str, args: dict[str, Any] | None = None) -> Any:
        box = self.work_dir / secrets.token_hex(8)
        box.mkdir(mode=0o700)
        try:
            proc = await asyncio.create_subprocess_exec(
                "/usr/bin/open", "-n", "-g", "-W",
                "--stdout", str(box / "out"), "--stderr", str(box / "err"),
                str(self.app), "--args", command, json.dumps(args or {}),
                stdin=asyncio.subprocess.DEVNULL,
                stdout=asyncio.subprocess.DEVNULL,
                stderr=asyncio.subprocess.DEVNULL,
                env={"PATH": "/usr/bin:/bin:/usr/sbin:/sbin", "HOME": str(Path.home())},
            )  # fmt: skip
            try:
                await asyncio.wait_for(proc.wait(), TIMEOUT_S)
            except TimeoutError:
                proc.kill()
                await proc.wait()
                raise ToolError(
                    "The calendar helper did not answer. macOS may be showing a permission "
                    "prompt for Ellie Helper on the Mac: allow it, then ask me again."
                ) from None
            out = box / "out"
            raw = out.read_bytes()[:MAX_OUTPUT_BYTES] if out.exists() else b""
        finally:
            shutil.rmtree(box, ignore_errors=True)
        try:
            reply = json.loads(raw)
        except ValueError:
            raise ToolError("The calendar helper gave no answer. Try again.") from None
        if not reply.get("ok"):
            raise ToolError(str(reply.get("error") or "The calendar helper failed.")[:300])
        return reply.get("result")


# ----- dates -----


def parse_moment(value: object, name: str, *, now: datetime) -> datetime:
    """'2026-12-15', '2026-12-15 14:00' or '2026-12-15T14:00' (local), or 'today'/'tomorrow'."""
    text = value.strip().lower() if isinstance(value, str) else ""
    tz = now.tzinfo
    if text in ("", "today", "now"):
        return now if text == "now" else datetime.combine(now.date(), time(), tz)
    if text == "tomorrow":
        return datetime.combine(now.date() + timedelta(days=1), time(), tz)
    try:
        if len(text) == 10:
            return datetime.combine(date.fromisoformat(text), time(), tz)
        moment = datetime.fromisoformat(text.replace(" ", "T"))
    except ValueError:
        raise ToolError(f"{name} must look like 2026-12-15 or 2026-12-15 14:00.") from None
    return moment if moment.tzinfo else moment.replace(tzinfo=tz)


def iso(moment: datetime) -> str:
    return moment.isoformat(timespec="seconds")


def show_event(e: dict[str, Any], tz) -> str:
    start = datetime.fromisoformat(e["start"]).astimezone(tz)
    end = datetime.fromisoformat(e["end"]).astimezone(tz)
    if e.get("all_day"):
        when = f"{start:%a %d %b}, all day"
    else:
        when = f"{start:%a %d %b %H:%M}–{end:%H:%M}"
    parts = [when, e.get("title", "(no title)")]
    if e.get("location"):
        parts.append(f"at {e['location']}")
    line = " · ".join(parts) + f" ({e.get('calendar', '')})"
    if e.get("attendees"):
        line += f"\n  with {', '.join(e['attendees'][:8])}"
    if e.get("notes"):
        line += f"\n  notes: {' '.join(str(e['notes']).split())[:200]}"
    if e.get("id") and e.get("writable"):
        # For calendar_delete_event. Read-only calendars get no id: nothing to delete.
        line += f"\n  id: {e['id']} · start: {start:%Y-%m-%d %H:%M}"
    return line


# ----- tools -----


def make_pim_tools(helper: PimHelper) -> list[Tool]:
    async def list_calendars(args: dict[str, Any], ctx: ToolContext) -> ToolResult:
        calendars = await helper.call("calendars")
        lines = [
            f"- {c['title']} ({c['account']})" + ("" if c.get("writable") else ", read-only")
            for c in calendars
        ]
        return ToolResult(
            "Calendars:\n" + ("\n".join(lines) or "(none)"), audit={"calendars": len(lines)}
        )

    async def events(args: dict[str, Any], ctx: ToolContext) -> ToolResult:
        now = ctx.now()
        start = parse_moment(args.get("from", "today"), "from", now=now)
        days = args.get("days", 1)
        end = start + timedelta(days=days)
        result = await helper.call(
            "events",
            {"start": iso(start), "end": iso(end), "query": args.get("query", ""), "limit": 100},
        )
        found = result.get("events", [])
        span = f"{start:%a %d %b}" + (
            f" to {end - timedelta(seconds=1):%a %d %b}" if days > 1 else ""
        )
        if not found:
            text = f"No events {span}" + (
                f" matching {args['query']!r}." if args.get("query") else "."
            )
        else:
            text = f"Events {span}:\n" + "\n".join(f"- {show_event(e, now.tzinfo)}" for e in found)
            if result.get("total", 0) > len(found):
                text += f"\n…and {result['total'] - len(found)} more."
        # Event titles, notes and invites can be written by other people.
        return ToolResult(text, untrusted=True, audit={"events": len(found)})

    def times(args: dict[str, Any], now: datetime) -> tuple[datetime, datetime]:
        start = parse_moment(args.get("start"), "start", now=now)
        if args.get("all_day"):
            start = datetime.combine(start.date(), time(), start.tzinfo)
            return start, start + timedelta(days=1)
        if args.get("end"):
            end = parse_moment(args["end"], "end", now=now)
        else:
            end = start + timedelta(minutes=args.get("duration_minutes", 60))
        if end <= start:
            raise ToolError("The event must end after it starts.")
        if start < now - timedelta(days=1):
            raise ToolError("That start time is in the past.")
        return start, end

    def check_add(args: dict[str, Any]) -> None:
        times(args, datetime.now().astimezone())

    def describe_add(args: dict[str, Any]) -> str:
        try:
            start, end = times(args, datetime.now().astimezone())
        except ToolError:
            return f"Add the event {args.get('title', '')!r}"
        when = (
            f"{start:%A %d %B %Y}, all day"
            if args.get("all_day")
            else f"{start:%A %d %B %Y, %H:%M}–{end:%H:%M}"
        )
        where = f" at {args['location']}" if args.get("location") else ""
        cal = args.get("calendar") or "your default calendar"
        return f"Add {args.get('title', '')!r} on {when}{where}, to {cal}"

    async def add_event(args: dict[str, Any], ctx: ToolContext) -> ToolResult:
        start, end = times(args, ctx.now())
        payload: dict[str, Any] = {
            "title": args["title"],
            "start": iso(start),
            "end": iso(end),
            "all_day": bool(args.get("all_day")),
            "location": args.get("location", ""),
            "notes": args.get("notes", ""),
        }
        if args.get("calendar"):
            wanted = args["calendar"].strip().lower()
            calendars = await helper.call("calendars")
            match = [c for c in calendars if c["title"].lower() == wanted]
            if not match:
                names = ", ".join(c["title"] for c in calendars if c.get("writable"))
                raise ToolError(f"No calendar called {args['calendar']!r}. Writable ones: {names}.")
            payload["calendar_id"] = match[0]["id"]
        event = await helper.call("create-event", payload)
        return ToolResult(
            f"Added: {show_event(event, ctx.now().tzinfo)}",
            audit={"calendar": event.get("calendar", "")[:40]},
        )

    def describe_delete(args: dict[str, Any]) -> str:
        try:
            start = parse_moment(args.get("start"), "start", now=datetime.now().astimezone())
            when = f"{start:%A %d %B %Y, %H:%M}"
        except ToolError:
            when = str(args.get("start", ""))
        return (
            f"Delete {args.get('title', '')!r} on {when} from the calendar (this occurrence only)"
        )

    async def delete_event(args: dict[str, Any], ctx: ToolContext) -> ToolResult:
        start = parse_moment(args["start"], "start", now=ctx.now())
        # The helper deletes only if id, title and start all match what was approved.
        event = await helper.call(
            "delete-event", {"id": args["event_id"], "title": args["title"], "start": iso(start)}
        )
        return ToolResult(
            f"Deleted: {show_event({**event, 'writable': False}, ctx.now().tzinfo)}",
            audit={"calendar": str(event.get("calendar", ""))[:40]},
        )

    async def contacts(args: dict[str, Any], ctx: ToolContext) -> ToolResult:
        people = await helper.call("contacts", {"query": args["query"], "limit": 10})
        if not people:
            return ToolResult(f"No contacts match {args['query']!r}.", audit={"results": 0})
        lines = []
        for person in people:
            line = f"- {person.get('name') or '(no name)'}"
            if person.get("organization"):
                line += f", {person['organization']}"
            if person.get("emails"):
                line += f"\n  email: {', '.join(person['emails'])}"
            if person.get("phones"):
                line += f"\n  phone: {', '.join(person['phones'])}"
            if person.get("birthday"):
                line += f"\n  birthday: {person['birthday']}"
            lines.append(line)
        return ToolResult("\n".join(lines), untrusted=True, audit={"results": len(people)})

    day = {"type": "string", "minLength": 3, "maxLength": 40}
    return [
        Tool(
            name="calendar_list",
            description="List Eldo's calendars (Google and others synced to the Mac).",
            parameters={"type": "object", "properties": {}},
            permission=Permission.READ,
            confirm=Confirm.NEVER,
            handler=list_calendars,
            describe=lambda a: "List calendars",
            timeout_s=TIMEOUT_S + 10,
        ),
        Tool(
            name="calendar_events",
            description=(
                "Read Eldo's calendar events. 'from' is a local date such as 2026-12-15, or "
                "'today' or 'tomorrow' (default today); 'days' is how many days (default 1, "
                "max 62); 'query' filters by words in the title, place or notes."
            ),
            parameters={
                "type": "object",
                "properties": {
                    "from": day,
                    "days": {"type": "integer", "minimum": 1, "maximum": MAX_DAYS},
                    "query": {"type": "string", "maxLength": 100},
                },
            },
            permission=Permission.READ,
            confirm=Confirm.NEVER,
            handler=events,
            describe=lambda a: "Read the calendar",
            timeout_s=TIMEOUT_S + 10,
        ),
        Tool(
            name="calendar_add_event",
            description=(
                "Add an event to Eldo's calendar. Times are local, such as 2026-12-15 14:00. "
                "Give end or duration_minutes (default 60), or all_day. calendar is a name "
                "from calendar_list (default: his default calendar)."
            ),
            parameters={
                "type": "object",
                "properties": {
                    "title": {"type": "string", "minLength": 1, "maxLength": 200},
                    "start": day,
                    "end": day,
                    "duration_minutes": {"type": "integer", "minimum": 5, "maximum": 1440},
                    "all_day": {"type": "boolean"},
                    "calendar": {"type": "string", "maxLength": 100},
                    "location": {"type": "string", "maxLength": 200},
                    "notes": {"type": "string", "maxLength": 2000},
                },
                "required": ["title", "start"],
            },
            permission=Permission.WRITE,
            confirm=Confirm.ALWAYS,
            handler=add_event,
            describe=describe_add,
            detail=lambda a: str(a.get("notes", "")),
            check=check_add,
            timeout_s=TIMEOUT_S + 10,
        ),
        Tool(
            name="calendar_delete_event",
            description=(
                "Delete one event from Eldo's calendar. First read it with calendar_events, "
                "then pass its id, its exact title and its start as listed. Deletes only "
                "that occurrence of a repeating event."
            ),
            parameters={
                "type": "object",
                "properties": {
                    "event_id": {"type": "string", "minLength": 1, "maxLength": 500},
                    "title": {"type": "string", "maxLength": 200},
                    "start": day,
                },
                "required": ["event_id", "title", "start"],
            },
            permission=Permission.WRITE,
            confirm=Confirm.ALWAYS,
            handler=delete_event,
            describe=describe_delete,
            check=lambda a: (
                parse_moment(a.get("start"), "start", now=datetime.now().astimezone()) and None
            ),
            timeout_s=TIMEOUT_S + 10,
        ),
        Tool(
            name="contacts_search",
            description="Find people in Eldo's contacts by name: email, phone, birthday.",
            parameters={
                "type": "object",
                "properties": {"query": {"type": "string", "minLength": 2, "maxLength": 100}},
                "required": ["query"],
            },
            permission=Permission.READ,
            confirm=Confirm.NEVER,
            handler=contacts,
            describe=lambda a: f"Search contacts for {a.get('query', '')}",
            timeout_s=TIMEOUT_S + 10,
        ),
    ]
