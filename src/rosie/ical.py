"""Your calendar, read only: today's events from an iCal (.ics) address or file.

Google Calendar (and Outlook) give every calendar a private iCal address. Rosie reads it
for the morning brief and when you ask "what's on my calendar tomorrow?". She never
changes the calendar: writing is a separate action (`calendar.write: ask`) with no tool.

    calendar:
      ics_url_env: ROSIE_CALENDAR_ICS   # the env var holding the secret address (.env)
      # ics_file: "D:/Rosie/calendar.ics"  # or an exported file

The address is a secret (anyone with it can read the calendar), so like API keys it lives
only in `.env`, referenced by variable name. A copy of the last good download is kept in
`<data_dir>/cache/calendar.ics`, so the brief still shows events when the network is down.

The parser is small and handles what calendars really send: folded lines, escaped text,
quoted parameters, UTC / TZID (IANA, Windows names and Outlook "(UTC+05:30) ..." labels) /
floating / all-day times, cancelled events, moved occurrences
(RECURRENCE-ID), EXDATE, and RRULE with FREQ DAILY / WEEKLY (BYDAY, WKST) / MONTHLY / YEARLY,
INTERVAL, COUNT and UNTIL. Rules it can't follow (e.g. "second Monday") show only their
first occurrence rather than guessing.
"""

from __future__ import annotations

import logging
import os
import re
from collections.abc import Callable, Iterator, Mapping
from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta, timezone, tzinfo
from pathlib import Path
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import httpx

from rosie.config import RosieConfig
from rosie.tools import ToolError, ToolRegistry

log = logging.getLogger("rosie.calendar")

MAX_ICS_BYTES = 5_000_000
MAX_STEPS = 20_000  # recurrence expansion cap: ~55 years of a daily event
_WEEKDAYS = ["MO", "TU", "WE", "TH", "FR", "SA", "SU"]


@dataclass
class Event:
    summary: str
    start: datetime | date  # date for all-day events
    end: datetime | date | None = None
    location: str = ""
    uid: str = ""
    rrule: dict[str, str] = field(default_factory=dict)
    exdates: set[datetime | date] = field(default_factory=set)
    recurrence_id: datetime | date | None = None
    cancelled: bool = False

    @property
    def all_day(self) -> bool:
        return not isinstance(self.start, datetime)


@dataclass(frozen=True)
class Occurrence:
    summary: str
    start: datetime | date
    end: datetime | date | None
    location: str

    @property
    def all_day(self) -> bool:
        return not isinstance(self.start, datetime)

    def line(self) -> str:
        where = f" ({self.location})" if self.location else ""
        if self.all_day:
            return f"all day: {self.summary}{where}"
        span = f"{self.start:%H:%M}"
        if isinstance(self.end, datetime) and self.end.date() == self.start.date():
            span += f"-{self.end:%H:%M}"
        return f"{span} {self.summary}{where}"


# ---- parsing ------------------------------------------------------------------------


def unfold(text: str) -> list[str]:
    """RFC 5545 lines longer than 75 octets continue on lines starting with a space/tab."""
    lines: list[str] = []
    for raw in text.replace("\r\n", "\n").replace("\r", "\n").split("\n"):
        if raw[:1] in (" ", "\t") and lines:
            lines[-1] += raw[1:]
        elif raw:
            lines.append(raw)
    return lines


def _split_outside_quotes(text: str, sep: str, maxsplit: int = -1) -> list[str]:
    """str.split, except that `sep` inside double quotes doesn't count."""
    parts, start, quoted = [], 0, False
    for i, ch in enumerate(text):
        if ch == '"':
            quoted = not quoted
        elif ch == sep and not quoted and maxsplit != 0:
            parts.append(text[start:i])
            start, maxsplit = i + 1, maxsplit - 1
    parts.append(text[start:])
    return parts


def split_property(line: str) -> tuple[str, dict[str, str], str]:
    """'DTSTART;TZID=Asia/Kolkata:20261208T090000' -> (DTSTART, {TZID: ...}, value).

    Parameter values may be quoted and contain ':' or ';' (Outlook writes
    TZID="(UTC+05:30) Chennai, Kolkata, Mumbai, New Delhi"), so the split ignores those."""
    head, value = (_split_outside_quotes(line, ":", 1) + [""])[:2]
    name, *params = _split_outside_quotes(head, ";")
    parsed = {}
    for param in params:
        key, _, val = param.partition("=")
        parsed[key.upper()] = val.strip('"')
    return name.upper(), parsed, value


def unescape(text: str) -> str:
    out, chars = [], iter(text)
    for ch in chars:
        if ch == "\\":
            nxt = next(chars, "")
            out.append("\n" if nxt in "nN" else nxt)
        else:
            out.append(ch)
    return "".join(out)


def parse_time(value: str, params: dict[str, str], zone: ZoneInfo) -> datetime | date:
    """An iCal DATE or DATE-TIME: a date if all-day, else an aware datetime in the event's
    own zone (TZID; UTC for a trailing Z; `zone` for floating times). Keeping the event's
    zone makes "every Monday 09:00 New York time" stay 09:00 there across DST changes."""
    value = value.strip()
    if params.get("VALUE") == "DATE" or (len(value) == 8 and value.isdigit()):
        return datetime.strptime(value, "%Y%m%d").date()
    moment = datetime.strptime(value.rstrip("Z")[:15], "%Y%m%dT%H%M%S")
    if value.endswith("Z"):
        return moment.replace(tzinfo=ZoneInfo("UTC"))
    if params.get("TZID"):
        return moment.replace(tzinfo=zone_for(params["TZID"], zone, moment))
    return moment.replace(tzinfo=zone)


# Outlook and Exchange write Windows time-zone names ("India Standard Time") instead of
# IANA ones ("Asia/Kolkata"). The common ones, so their events land at the right hour.
WINDOWS_ZONES = {
    "India Standard Time": "Asia/Kolkata",
    "Sri Lanka Standard Time": "Asia/Colombo",
    "Nepal Standard Time": "Asia/Kathmandu",
    "Bangladesh Standard Time": "Asia/Dhaka",
    "Pakistan Standard Time": "Asia/Karachi",
    "West Asia Standard Time": "Asia/Tashkent",
    "Arabian Standard Time": "Asia/Dubai",
    "Arab Standard Time": "Asia/Riyadh",
    "Myanmar Standard Time": "Asia/Yangon",
    "SE Asia Standard Time": "Asia/Bangkok",
    "Singapore Standard Time": "Asia/Singapore",
    "China Standard Time": "Asia/Shanghai",
    "Taipei Standard Time": "Asia/Taipei",
    "Tokyo Standard Time": "Asia/Tokyo",
    "Korea Standard Time": "Asia/Seoul",
    "W. Australia Standard Time": "Australia/Perth",
    "AUS Eastern Standard Time": "Australia/Sydney",
    "New Zealand Standard Time": "Pacific/Auckland",
    "UTC": "UTC",
    "GMT Standard Time": "Europe/London",
    "Greenwich Standard Time": "Atlantic/Reykjavik",
    "W. Europe Standard Time": "Europe/Berlin",
    "Romance Standard Time": "Europe/Paris",
    "Central Europe Standard Time": "Europe/Budapest",
    "Central European Standard Time": "Europe/Warsaw",
    "GTB Standard Time": "Europe/Bucharest",
    "FLE Standard Time": "Europe/Helsinki",
    "Turkey Standard Time": "Europe/Istanbul",
    "Russian Standard Time": "Europe/Moscow",
    "Israel Standard Time": "Asia/Jerusalem",
    "Egypt Standard Time": "Africa/Cairo",
    "South Africa Standard Time": "Africa/Johannesburg",
    "Atlantic Standard Time": "America/Halifax",
    "Eastern Standard Time": "America/New_York",
    "Central Standard Time": "America/Chicago",
    "Canada Central Standard Time": "America/Regina",
    "Mountain Standard Time": "America/Denver",
    "US Mountain Standard Time": "America/Phoenix",
    "Pacific Standard Time": "America/Los_Angeles",
    "Alaskan Standard Time": "America/Anchorage",
    "Hawaiian Standard Time": "Pacific/Honolulu",
    "E. South America Standard Time": "America/Sao_Paulo",
}
_UTC_LABEL = re.compile(r"^\(UTC(?:([+-])(\d{1,2}):(\d{2}))?\)")


def zone_for(tzid: str, fallback: ZoneInfo, moment: datetime) -> tzinfo:
    """The time zone a TZID names: an IANA name, a Windows name, or an Outlook label like
    "(UTC+05:30) Chennai, Kolkata". Unknown names use `fallback`, with a warning."""
    name = WINDOWS_ZONES.get(tzid.strip(), tzid.strip())
    try:
        return ZoneInfo(name)
    except (ZoneInfoNotFoundError, ValueError):
        pass
    label = _UTC_LABEL.match(tzid.strip())
    if label:
        sign, hours, minutes = label.groups()
        offset = timedelta(hours=int(hours or 0), minutes=int(minutes or 0))
        offset = -offset if sign == "-" else offset
        if fallback.utcoffset(moment) == offset:
            return fallback  # your own zone: keeps its daylight-saving rules
        return timezone(offset)  # a label has no DST rules; its fixed offset is the best
    log.warning("calendar: unknown time zone %r, using %s", tzid, fallback.key)
    return fallback


def _local(moment: datetime | date, zone: ZoneInfo) -> datetime | date:
    return moment.astimezone(zone) if isinstance(moment, datetime) else moment


def parse_ics(text: str, zone: ZoneInfo) -> list[Event]:
    events: list[Event] = []
    current: Event | None = None
    depth = 0  # VALARM and friends nest inside VEVENT; skip their properties
    for line in unfold(text):
        name, params, value = split_property(line)
        if name == "BEGIN" and value.upper() == "VEVENT":
            current, depth = Event(summary="", start=date.min), 0
            continue
        if current is None:
            continue
        if name == "BEGIN":
            depth += 1
        elif name == "END" and value.upper() == "VEVENT":
            if current.start != date.min:
                events.append(current)
            current = None
        elif name == "END":
            depth = max(0, depth - 1)
        elif depth:
            continue
        else:
            try:
                _set(current, name, params, value, zone)
            except ValueError as exc:
                log.warning("calendar: skipped a bad %s line (%s)", name, exc)
    return events


def _set(event: Event, name: str, params: dict[str, str], value: str, zone: ZoneInfo) -> None:
    if name == "SUMMARY":
        event.summary = unescape(value).strip()
    elif name == "LOCATION":
        event.location = unescape(value).strip()
    elif name == "UID":
        event.uid = value.strip()
    elif name == "DTSTART":
        event.start = parse_time(value, params, zone)
    elif name == "DTEND":
        event.end = parse_time(value, params, zone)
    elif name == "RRULE":
        event.rrule = {
            k.upper(): v for k, _, v in (p.partition("=") for p in value.split(";")) if k
        }
    elif name == "EXDATE":
        event.exdates |= {parse_time(v, params, zone) for v in value.split(",") if v}
    elif name == "RECURRENCE-ID":
        event.recurrence_id = parse_time(value, params, zone)
    elif name == "STATUS":
        event.cancelled = value.strip().upper() == "CANCELLED"


# ---- recurrence ---------------------------------------------------------------------


def _add_months(day: date, months: int) -> date | None:
    """Same day-of-month `months` later, or None if that month is too short (Jan 31 + 1)."""
    month0 = day.month - 1 + months
    year, month = day.year + month0 // 12, month0 % 12 + 1
    try:
        return day.replace(year=year, month=month)
    except ValueError:
        return None


def _supported(rule: dict[str, str]) -> bool:
    if rule.get("FREQ") not in {"DAILY", "WEEKLY", "MONTHLY", "YEARLY"}:
        return False
    extra = set(rule) - {"FREQ", "INTERVAL", "COUNT", "UNTIL", "BYDAY", "WKST"}
    if extra:
        return False
    if rule.get("WKST", "MO") not in _WEEKDAYS:
        return False
    if "BYDAY" in rule:  # only plain weekdays on a weekly rule ("MO,WE"), not "2MO"
        return rule["FREQ"] == "WEEKLY" and all(d in _WEEKDAYS for d in rule["BYDAY"].split(","))
    return True


def _starts(event: Event, zone: ZoneInfo) -> Iterator[datetime | date]:
    """Every start of a recurring event, in order, honouring COUNT and UNTIL."""
    rule = event.rrule
    interval = max(1, int(rule.get("INTERVAL", "1") or 1))
    count = int(rule["COUNT"]) if rule.get("COUNT", "").isdigit() else None
    until = parse_time(rule["UNTIL"], {}, zone) if rule.get("UNTIL") else None
    first = event.start
    first_day = _day_of(first)

    def at(day: date) -> datetime | date:
        if isinstance(first, datetime):  # same wall-clock time, even across DST
            return datetime.combine(day, first.timetz().replace(tzinfo=None), first.tzinfo)
        return day

    def days() -> Iterator[date]:
        freq = rule["FREQ"]
        if freq == "DAILY":
            for n in range(MAX_STEPS):
                yield first_day + timedelta(days=n * interval)
        elif freq == "WEEKLY":
            byday = rule.get("BYDAY", _WEEKDAYS[first_day.weekday()])
            # Weeks start on WKST (Monday unless the rule says otherwise). It matters for
            # "every 2 weeks on SU,MO": with WKST=SU those two days are in the same week.
            wkst = _WEEKDAYS.index(rule.get("WKST", "MO"))
            offsets = sorted((_WEEKDAYS.index(d) - wkst) % 7 for d in byday.split(","))
            week0 = first_day - timedelta(days=(first_day.weekday() - wkst) % 7)
            for n in range(MAX_STEPS):
                week = week0 + timedelta(weeks=n * interval)
                for offset in offsets:
                    day = week + timedelta(days=offset)
                    if day >= first_day:
                        yield day
        else:
            step = 1 if rule["FREQ"] == "MONTHLY" else 12
            for n in range(MAX_STEPS):
                day = _add_months(first_day, n * interval * step)
                if day is not None:
                    yield day

    for produced, day in enumerate(days(), 1):
        start = at(day)
        if until is not None and _after(start, until):
            return
        yield start
        if count is not None and produced >= count:
            return


def _after(a: datetime | date, b: datetime | date) -> bool:
    if isinstance(a, datetime) and not isinstance(b, datetime):
        return a.date() > b
    if isinstance(b, datetime) and not isinstance(a, datetime):
        return a > b.date()
    return a > b  # type: ignore[operator]


def _day_of(moment: datetime | date) -> date:
    return moment.date() if isinstance(moment, datetime) else moment


def occurrences_on(events: list[Event], day: date, zone: ZoneInfo) -> list[Occurrence]:
    """Everything on `day` (local), all-day events first, then by start time.

    One malformed event (a bad RRULE, mixed date kinds no parser rule covers) is skipped
    with a warning; it never hides the rest of the day."""
    moved = {(e.uid, e.recurrence_id) for e in events if e.recurrence_id is not None}
    found: list[Occurrence] = []
    for event in events:
        if event.cancelled:
            continue
        try:
            found.extend(_event_on(event, day, zone, moved))
        except (ValueError, TypeError, OverflowError) as exc:
            title = event.summary or event.uid or "(no title)"
            log.warning("calendar: skipped the event %r (%s)", title, exc)
    return sorted(found, key=lambda o: (not o.all_day, str(o.start)))


def _length(event: Event) -> timedelta | None:
    """How long each occurrence lasts. Some exporters mix an all-day DTSTART with a timed
    DTEND (or the reverse); the start decides the kind, as calendar apps do."""
    start, end = event.start, event.end
    if end is None:
        return None
    if not isinstance(start, datetime) and isinstance(end, datetime):
        end = end.date()
    elif isinstance(start, datetime) and not isinstance(end, datetime):
        return None
    return end - start  # type: ignore[operator]


def _event_on(
    event: Event, day: date, zone: ZoneInfo, moved: set[tuple[str, datetime | date | None]]
) -> list[Occurrence]:
    found: list[Occurrence] = []
    length = _length(event)
    if event.rrule and event.recurrence_id is None and _supported(event.rrule):
        starts: Iterator[datetime | date] = _starts(event, zone)
    else:
        starts = iter([event.start])
    for start in starts:
        local_start = _local(start, zone)
        start_day = _day_of(local_start)
        if start_day > day:
            break
        if start in event.exdates or (event.uid, start) in moved:
            continue
        end = _local(start + length, zone) if length is not None else None
        last_day = _day_of(end) if end is not None else start_day
        if end is not None and (
            event.all_day
            or end
            == datetime.combine(
                last_day,
                time(),
                end.tzinfo,  # type: ignore[union-attr]
            )
        ):
            last_day -= timedelta(days=1)  # an end at midnight doesn't touch that day
        if start_day <= day <= max(start_day, last_day):
            title = event.summary or "(no title)"
            found.append(Occurrence(title, local_start, end, event.location))
    return found


# ---- fetching -----------------------------------------------------------------------


class CalendarError(RuntimeError):
    """No calendar could be read (not set up, unreachable and no cached copy)."""


class Calendar:
    def __init__(
        self,
        zone: ZoneInfo,
        cache: Path,
        url: str | None = None,
        file: Path | None = None,
        http: httpx.Client | None = None,
        missing: str = "no calendar set up (calendar: in rosie.yaml, docs/HANDS.md)",
    ) -> None:
        self.missing = missing  # what to say when there's neither a file nor an address
        self.zone = zone
        self.cache = cache
        self.url = url.replace("webcal://", "https://", 1) if url else None
        self.file = file
        self.http = http

    def _download(self) -> str:
        assert self.url is not None
        http = self.http or httpx.Client(timeout=15.0, follow_redirects=True)
        response = http.get(self.url)
        if response.status_code != 200:
            raise CalendarError(f"the calendar address answered {response.status_code}")
        if len(response.content) > MAX_ICS_BYTES:
            raise CalendarError("the calendar is larger than 5 MB")
        text = response.text
        if "BEGIN:VCALENDAR" not in text[:2000]:
            raise CalendarError("that address doesn't give an iCal calendar")
        return text

    def text(self, use_cache: bool = True) -> str:
        """The calendar's iCal text. `use_cache=False` reports a failed download even when
        a cached copy exists (rosie doctor wants the truth, the brief wants events)."""
        if self.file is not None:
            try:
                return self.file.read_text(encoding="utf-8", errors="replace")
            except OSError as exc:
                raise CalendarError(f"can't read {self.file}: {exc.strerror}") from exc
        if self.url is None:
            raise CalendarError(self.missing)
        try:
            text = self._download()
        except (httpx.HTTPError, CalendarError) as exc:
            if use_cache and self.cache.is_file():
                log.warning("calendar: using the cached copy (%s)", exc)
                return self.cache.read_text(encoding="utf-8")
            if isinstance(exc, CalendarError):
                raise
            raise CalendarError(f"couldn't reach the calendar ({exc.__class__.__name__})") from exc
        self.cache.parent.mkdir(parents=True, exist_ok=True)
        self.cache.write_text(text, encoding="utf-8")
        return text

    def on(self, day: date) -> list[Occurrence]:
        return occurrences_on(parse_ics(self.text(), self.zone), day, self.zone)


def calendar_of(config: RosieConfig, environ: Mapping[str, str] | None = None) -> Calendar | None:
    """The read-only calendar, or None when rosie.yaml doesn't set one up."""
    if not config.calendar.enabled:
        return None
    environ = os.environ if environ is None else environ
    name = config.calendar.ics_url_env
    url = environ.get(name, "").strip() if name else None
    return Calendar(
        ZoneInfo(config.timezone),
        config.data_dir / "cache" / "calendar.ics",
        url=url or None,
        file=config.calendar.ics_file,
        missing=f"{name} isn't set in .env (the calendar's secret iCal address)",
    )


def brief_lines(calendar: Calendar, day: date) -> list[str]:
    """Calendar lines for the morning brief; a broken calendar never breaks the brief."""
    try:
        return [o.line() for o in calendar.on(day)]
    except CalendarError as exc:
        return [f"(calendar not read: {exc})"]
    except Exception as exc:  # a parser bug must not cost the tasks and reminders too
        log.exception("calendar: reading failed")
        return [f"(calendar not read: {exc.__class__.__name__}, see the log)"]


def parse_day(text: str, today: date) -> date:
    words = {"today": 0, "tomorrow": 1, "yesterday": -1}
    key = text.strip().lower()
    if not key:
        return today
    if key in words:
        return today + timedelta(days=words[key])
    try:
        return date.fromisoformat(key)
    except ValueError:
        raise ToolError("give the day as today, tomorrow or YYYY-MM-DD") from None


def register_calendar_tool(
    registry: ToolRegistry, calendar: Calendar, today: Callable[[], date]
) -> None:
    @registry.tool(
        "calendar_events",
        "List the user's calendar events on one day (read only).",
        tier="read",
        action="calendar.read",
        parameters={
            "type": "object",
            "properties": {
                "day": {
                    "type": "string",
                    "description": "today (default), tomorrow, or a date YYYY-MM-DD",
                }
            },
            "required": [],
        },
    )
    def _calendar_events(day: str = "today") -> str:
        when = parse_day(day, today())
        try:
            events = calendar.on(when)
        except CalendarError as exc:
            raise ToolError(str(exc)) from exc
        if not events:
            return f"Nothing on the calendar for {when:%a %d %b}."
        return f"Calendar, {when:%a %d %b}:\n" + "\n".join(f"- {o.line()}" for o in events)
