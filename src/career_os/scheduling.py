"""Bounded UTC cursor arithmetic for the three supported schedule kinds."""

from dataclasses import dataclass
from datetime import date, datetime, time, timedelta, timezone
from sqlite3 import Row
import re
from zoneinfo import ZoneInfo


BATCH_LIMIT = 20


@dataclass(frozen=True)
class Slot:
    occurrence: int
    successor: int | None
    skipped: int = 0


def _instants(local: datetime, zone: ZoneInfo) -> list[int]:
    if local.tzinfo is not None or local.microsecond:
        raise ValueError("Use local time without an offset or fractional seconds.")
    candidates = set()
    for fold in (0, 1):
        utc = local.replace(tzinfo=zone, fold=fold).astimezone(timezone.utc)
        if utc.astimezone(zone).replace(tzinfo=None) == local:
            candidates.add(int(utc.timestamp()))
    return sorted(candidates)


def resolve_once(local: datetime, zone: str, fold: int | None = None) -> int:
    options = _instants(local, ZoneInfo(zone))
    if not options:
        raise ValueError("Nonexistent local time.")
    if len(options) == 2 and fold not in (0, 1):
        raise ValueError("Choose the earlier or later occurrence.")
    if fold not in (None, 0, 1) or (fold == 1 and len(options) == 1):
        raise ValueError("Invalid fold.")
    return options[fold or 0]


def _day(epoch: int, zone: ZoneInfo) -> date:
    return datetime.fromtimestamp(epoch, timezone.utc).astimezone(zone).date()


def _candidate(day: date, wall: str, zone: ZoneInfo) -> int | None:
    if not re.fullmatch(r"(?:[01][0-9]|2[0-3]):[0-5][0-9]", wall):
        raise ValueError("Expected HH:MM.")
    clock = time.fromisoformat(wall)
    options = _instants(datetime.combine(day, clock), zone)
    return options[0] if options else None


def first_daily(now: int, wall: str, zone: str) -> int:
    tz = ZoneInfo(zone)
    today = _day(now, tz)
    for delta in range(3):
        value = _candidate(today + timedelta(days=delta), wall, tz)
        if value is not None and value >= now:
            return value
    raise ValueError("Cannot resolve next daily occurrence.")


def due_slot(row: Row, now: int) -> Slot:
    """Resolve one latest slot without iterating over missed intervals or days."""
    due = row["next_due_utc"]
    if due is None or due > now:
        raise ValueError("No due occurrence.")
    tz = ZoneInfo(row["zone"])
    if row["kind"] == "once":
        if row["anchor_utc"] != due:
            raise ValueError("Invalid one-time cursor.")
        return Slot(due, None)
    if row["kind"] == "interval":
        interval = row["interval_s"]
        anchor = row["anchor_utc"]
        if interval < 60 or due < anchor or (due - anchor) % interval:
            raise ValueError("Invalid interval cursor.")
        skipped = (now - due) // interval
        latest = due + skipped * interval
        if latest + interval > 2**63 - 1:
            raise OverflowError("Interval successor outside SQLite range.")
        return Slot(latest, latest + interval, skipped)
    if row["kind"] != "daily":
        raise ValueError("Unknown rule.")
    wall = row["local_time"]
    start = _day(due, tz)
    today = _day(now, tz)
    if _candidate(start, wall, tz) != due:
        raise ValueError("Invalid daily cursor.")
    latest = due
    for delta in range(3):
        candidate = _candidate(today - timedelta(days=delta), wall, tz)
        if candidate is not None and due <= candidate <= now:
            latest = candidate
            break
    successor = first_daily(now + 1, wall, row["zone"])
    return Slot(latest, successor, max(0, (_day(successor, tz) - start).days - 1))
