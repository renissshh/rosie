"""Read-only calendar: iCal parsing, recurrence, fetching with a cache, brief and tool."""

from __future__ import annotations

from datetime import date, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import httpx
import pytest

from rosie.__main__ import build_registry
from rosie.brief import build_brief
from rosie.config import CalendarConfig, RosieConfig
from rosie.ical import (
    WINDOWS_ZONES,
    Calendar,
    CalendarError,
    brief_lines,
    calendar_of,
    occurrences_on,
    parse_day,
    parse_ics,
    split_property,
    unescape,
    unfold,
    zone_for,
)
from rosie.safety import PermissionPolicy, SafetyGate
from rosie.tasks import TaskStore
from rosie.tools import ToolError
from rosie.vault_writer import VaultWriter

IST = ZoneInfo("Asia/Kolkata")


def ics(*events: str) -> str:
    body = "".join(f"BEGIN:VEVENT\r\n{e.strip()}\r\nEND:VEVENT\r\n" for e in events)
    return f"BEGIN:VCALENDAR\r\nVERSION:2.0\r\nPRODID:-//Google Inc//EN\r\n{body}END:VCALENDAR\r\n"


def lines_on(text: str, day: date) -> list[str]:
    return [o.line() for o in occurrences_on(parse_ics(text, IST), day, IST)]


LAB = """UID:lab@x
SUMMARY:DBMS lab
LOCATION:Block J\\, room 4
DTSTART;TZID=Asia/Kolkata:20261208T100000
DTEND;TZID=Asia/Kolkata:20261208T110000"""


def test_unfold_and_unescape() -> None:
    assert unfold("SUMMARY:A long\r\n  title\r\n\t continued\r\nUID:1\r\n") == [
        "SUMMARY:A long title continued",
        "UID:1",
    ]
    assert unescape(r"a\, b\; c\\d\nnext") == "a, b; c\\d\nnext"


def test_single_event_with_tzid_and_escapes() -> None:
    assert lines_on(ics(LAB), date(2026, 12, 8)) == ["10:00-11:00 DBMS lab (Block J, room 4)"]
    assert lines_on(ics(LAB), date(2026, 12, 9)) == []


def test_utc_times_become_local() -> None:
    event = "SUMMARY:Call\nDTSTART:20261208T033000Z\nDTEND:20261208T040000Z"
    assert lines_on(ics(event), date(2026, 12, 8)) == ["09:00-09:30 Call"]


def test_other_zones_and_floating_times() -> None:
    ny = "SUMMARY:NY standup\nDTSTART;TZID=America/New_York:20261207T230000"
    assert lines_on(ics(ny), date(2026, 12, 8)) == ["09:30 NY standup"]  # next day in IST
    floating = "SUMMARY:Gym\nDTSTART:20261208T180000"
    assert lines_on(ics(floating), date(2026, 12, 8)) == ["18:00 Gym"]
    bad_zone = "SUMMARY:Odd\nDTSTART;TZID=Mars/Olympus:20261208T070000"
    assert lines_on(ics(bad_zone), date(2026, 12, 8)) == ["07:00 Odd"]  # falls back to IST


def test_all_day_events_span_days_and_come_first() -> None:
    trip = "SUMMARY:Exams\nDTSTART;VALUE=DATE:20261214\nDTEND;VALUE=DATE:20261217"
    text = ics(LAB.replace("20261208", "20261215"), trip)
    assert lines_on(text, date(2026, 12, 15)) == [
        "all day: Exams",
        "10:00-11:00 DBMS lab (Block J, room 4)",
    ]
    assert lines_on(text, date(2026, 12, 16)) == ["all day: Exams"]
    assert lines_on(text, date(2026, 12, 17)) == []  # DTEND is exclusive


def test_overnight_event_shows_on_both_days_but_not_after_midnight_end() -> None:
    night = "SUMMARY:Hackathon\nDTSTART:20261208T200000\nDTEND:20261209T020000"
    assert lines_on(ics(night), date(2026, 12, 9)) == ["20:00 Hackathon"]
    late = "SUMMARY:Movie\nDTSTART:20261208T220000\nDTEND:20261209T000000"
    assert lines_on(ics(late), date(2026, 12, 9)) == []


def test_cancelled_events_and_alarms_are_ignored() -> None:
    cancelled = LAB + "\nSTATUS:CANCELLED"
    alarm = "SUMMARY:Real\nDTSTART:20261208T080000\nBEGIN:VALARM\nSUMMARY:Alarm text\nEND:VALARM"
    assert lines_on(ics(cancelled, alarm), date(2026, 12, 8)) == ["08:00 Real"]


def test_weekly_byday_with_exdate_and_moved_occurrence() -> None:
    weekly = """UID:lec@x
SUMMARY:OS lecture
DTSTART;TZID=Asia/Kolkata:20261207T090000
DTEND;TZID=Asia/Kolkata:20261207T100000
RRULE:FREQ=WEEKLY;BYDAY=MO,WE
EXDATE;TZID=Asia/Kolkata:20261209T090000"""
    moved = """UID:lec@x
RECURRENCE-ID;TZID=Asia/Kolkata:20261214T090000
SUMMARY:OS lecture (moved)
DTSTART;TZID=Asia/Kolkata:20261214T140000
DTEND;TZID=Asia/Kolkata:20261214T150000"""
    text = ics(weekly, moved)
    assert lines_on(text, date(2026, 12, 7)) == ["09:00-10:00 OS lecture"]
    assert lines_on(text, date(2026, 12, 8)) == []
    assert lines_on(text, date(2026, 12, 9)) == []  # EXDATE
    assert lines_on(text, date(2026, 12, 16)) == ["09:00-10:00 OS lecture"]
    assert lines_on(text, date(2026, 12, 14)) == ["14:00-15:00 OS lecture (moved)"]
    assert lines_on(text, date(2026, 12, 6)) == []  # before it starts


def test_daily_interval_count_and_until() -> None:
    every2 = "SUMMARY:Run\nDTSTART:20261201T060000\nRRULE:FREQ=DAILY;INTERVAL=2;COUNT=3"
    days = [d for d in range(1, 10) if lines_on(ics(every2), date(2026, 12, d))]
    assert days == [1, 3, 5]
    until = "SUMMARY:Rev\nDTSTART:20261201T060000\nRRULE:FREQ=DAILY;UNTIL=20261203T235959Z"
    days = [d for d in range(1, 10) if lines_on(ics(until), date(2026, 12, d))]
    assert days == [1, 2, 3]


def test_monthly_and_yearly() -> None:
    rent = "SUMMARY:Rent\nDTSTART;VALUE=DATE:20260131\nRRULE:FREQ=MONTHLY"
    assert lines_on(ics(rent), date(2026, 3, 31)) == ["all day: Rent"]
    assert lines_on(ics(rent), date(2026, 2, 28)) == []  # no Feb 31: skipped, not moved
    bday = "SUMMARY:Birthday\nDTSTART;VALUE=DATE:20001224\nRRULE:FREQ=YEARLY"
    assert lines_on(ics(bday), date(2026, 12, 24)) == ["all day: Birthday"]


def test_unsupported_rules_show_only_the_first_occurrence() -> None:
    second_monday = "SUMMARY:Club\nDTSTART:20261214T170000\nRRULE:FREQ=MONTHLY;BYDAY=2MO"
    assert lines_on(ics(second_monday), date(2026, 12, 14)) == ["17:00 Club"]
    assert lines_on(ics(second_monday), date(2027, 1, 11)) == []


def test_bad_lines_are_skipped_not_fatal() -> None:
    broken = "SUMMARY:Broken\nDTSTART:not-a-date"
    assert lines_on(ics(broken, LAB), date(2026, 12, 8)) == [
        "10:00-11:00 DBMS lab (Block J, room 4)"
    ]


def test_one_malformed_event_never_hides_the_rest_of_the_day() -> None:
    bad_until = "UID:a\nSUMMARY:Gym\nDTSTART:20261201T070000\nRRULE:FREQ=DAILY;UNTIL=soon"
    bad_interval = "UID:b\nSUMMARY:Walk\nDTSTART:20261201T060000\nRRULE:FREQ=DAILY;INTERVAL=x"
    assert lines_on(ics(bad_until, bad_interval, LAB), date(2026, 12, 8)) == [
        "10:00-11:00 DBMS lab (Block J, room 4)"
    ]


def test_an_all_day_start_with_a_timed_end_is_still_all_day() -> None:
    mixed = "UID:c\nSUMMARY:Fest\nDTSTART;VALUE=DATE:20261208\nDTEND:20261210T000000"
    assert lines_on(ics(mixed), date(2026, 12, 9)) == ["all day: Fest"]
    assert lines_on(ics(mixed), date(2026, 12, 10)) == []
    timed_start = "UID:d\nSUMMARY:Viva\nDTSTART:20261208T140000\nDTEND;VALUE=DATE:20261209"
    assert lines_on(ics(timed_start), date(2026, 12, 8)) == ["14:00 Viva"]


def test_the_brief_survives_an_unexpected_calendar_error(tmp_path: Path) -> None:
    class Exploding(Calendar):
        def on(self, day: date) -> list:
            raise KeyError("parser bug")

    lines = brief_lines(Exploding(IST, tmp_path / "c.ics"), date(2026, 12, 8))
    assert lines == ["(calendar not read: KeyError, see the log)"]


def test_quoted_parameters_may_contain_colons_and_semicolons() -> None:
    assert split_property('LOCATION;ALTREP="http://x.org/a;b":Hall 2') == (
        "LOCATION",
        {"ALTREP": "http://x.org/a;b"},
        "Hall 2",
    )
    outlook = (
        "UID:o1\nSUMMARY:Seminar\n"
        'DTSTART;TZID="(UTC+05:30) Chennai, Kolkata, Mumbai, New Delhi":20261208T090000\n'
        'DTEND;TZID="(UTC+05:30) Chennai, Kolkata, Mumbai, New Delhi":20261208T100000'
    )
    assert lines_on(ics(outlook), date(2026, 12, 8)) == ["09:00-10:00 Seminar"]


def test_windows_time_zone_names_from_outlook() -> None:
    meeting = (
        "UID:o2\nSUMMARY:Standup\n"
        "DTSTART;TZID=Pacific Standard Time:20261208T090000\n"
        "DTEND;TZID=Pacific Standard Time:20261208T093000"
    )
    # 09:00 in Los Angeles (UTC-8 in December) is 22:30 in India.
    assert lines_on(ics(meeting), date(2026, 12, 8)) == ["22:30-23:00 Standup"]
    assert lines_on(ics(meeting.replace("Pacific", "India")), date(2026, 12, 8)) == [
        "09:00-09:30 Standup"
    ]


def test_every_windows_zone_name_maps_to_a_real_zone() -> None:
    for windows, iana in WINDOWS_ZONES.items():
        assert ZoneInfo(iana).key == iana, windows


def test_utc_labels_and_unknown_names() -> None:
    moment = datetime(2026, 12, 8, 9, 0)
    assert zone_for("(UTC+05:30) Chennai, Kolkata", IST, moment) is IST
    other = zone_for("(UTC-03:00) Brasilia", IST, moment)
    assert other.utcoffset(moment) == timedelta(hours=-3)
    assert zone_for("(UTC) Dublin, Edinburgh", IST, moment).utcoffset(moment) == timedelta(0)
    assert zone_for("Mars Standard Time", IST, moment) is IST


def test_fortnightly_rules_count_weeks_from_wkst() -> None:
    # Dec 6, 2026 is a Sunday. Every 2 weeks on Sunday and Monday, weeks starting Sunday:
    # Sun 6 + Mon 7 are one week, then Sun 20 + Mon 21.
    rule = "UID:w\nSUMMARY:Tutor\nDTSTART:20261206T180000\nRRULE:FREQ=WEEKLY;INTERVAL=2;"
    sunday_weeks = ics(rule + "WKST=SU;BYDAY=SU,MO")
    on = [d for d in range(6, 23) if lines_on(sunday_weeks, date(2026, 12, d))]
    assert on == [6, 7, 20, 21]
    # The default Monday-start week puts Mon 7 in the *next* week, which is skipped.
    monday_weeks = ics(rule + "BYDAY=SU,MO")
    assert [d for d in range(6, 23) if lines_on(monday_weeks, date(2026, 12, d))] == [6, 14, 20]


def test_a_bad_wkst_shows_only_the_first_occurrence() -> None:
    odd = "UID:z\nSUMMARY:X\nDTSTART:20261207T100000\nRRULE:FREQ=WEEKLY;WKST=XX"
    assert lines_on(ics(odd), date(2026, 12, 7)) == ["10:00 X"]
    assert lines_on(ics(odd), date(2026, 12, 14)) == []


# ---- fetching, cache, brief, tool ---------------------------------------------------

URL = "https://calendar.google.com/calendar/ical/secret/basic.ics"


def http(status: int = 200, body: str = ics(LAB), seen: list | None = None) -> httpx.Client:
    def handler(request: httpx.Request) -> httpx.Response:
        if seen is not None:
            seen.append(str(request.url))
        return httpx.Response(status, text=body)

    return httpx.Client(transport=httpx.MockTransport(handler))


def test_download_caches_and_falls_back_to_cache(tmp_path: Path) -> None:
    cache = tmp_path / "cache" / "calendar.ics"
    seen: list[str] = []
    cal = Calendar(IST, cache, url=URL.replace("https://", "webcal://"), http=http(seen=seen))
    assert [o.summary for o in cal.on(date(2026, 12, 8))] == ["DBMS lab"]
    assert seen == [URL] and cache.is_file()

    offline = Calendar(IST, cache, url=URL, http=http(500))
    assert [o.summary for o in offline.on(date(2026, 12, 8))] == ["DBMS lab"]


def test_errors_without_cache(tmp_path: Path) -> None:
    cache = tmp_path / "calendar.ics"
    with pytest.raises(CalendarError, match="answered 404"):
        Calendar(IST, cache, url=URL, http=http(404)).text()
    with pytest.raises(CalendarError, match="doesn't give an iCal"):
        Calendar(IST, cache, url=URL, http=http(body="<html>login</html>")).text()
    with pytest.raises(CalendarError, match="no calendar set up"):
        Calendar(IST, cache).text()
    with pytest.raises(CalendarError, match="can't read"):
        Calendar(IST, cache, file=tmp_path / "missing.ics").text()


def test_file_source(tmp_path: Path) -> None:
    file = tmp_path / "export.ics"
    file.write_text(ics(LAB), encoding="utf-8")
    assert Calendar(IST, tmp_path / "c.ics", file=file).on(date(2026, 12, 8))


def test_brief_shows_calendar_and_survives_a_broken_one(tmp_path: Path) -> None:
    tasks = TaskStore(VaultWriter(tmp_path / "vault"), today=lambda: date(2026, 12, 8))
    good = Calendar(IST, tmp_path / "c.ics", url=URL, http=http())
    text = build_brief(tasks, calendar=lambda day: brief_lines(good, day))
    assert "## Calendar\n- 10:00-11:00 DBMS lab (Block J, room 4)\n" in text
    broken = Calendar(IST, tmp_path / "none.ics", url=URL, http=http(500))
    text = build_brief(tasks, calendar=lambda day: brief_lines(broken, day))
    assert "## Calendar\n- (calendar not read: the calendar address answered 500)" in text
    empty = Calendar(IST, tmp_path / "e.ics", url=URL, http=http(body=ics()))
    assert "## Calendar\n- Nothing scheduled." in build_brief(
        tasks, calendar=lambda day: brief_lines(empty, day)
    )
    assert "## Calendar" not in build_brief(tasks)


def test_parse_day() -> None:
    today = date(2026, 12, 8)
    assert parse_day("", today) == today
    assert parse_day("Tomorrow", today) == date(2026, 12, 9)
    assert parse_day("2026-12-25", today) == date(2026, 12, 25)
    with pytest.raises(ToolError):
        parse_day("next tuesday", today)


def test_config_wiring_reads_the_address_from_env_only(tmp_path: Path) -> None:
    assert calendar_of(RosieConfig(data_dir=tmp_path)) is None
    assert "calendar_events" not in build_registry(RosieConfig(data_dir=tmp_path)).names()

    config = RosieConfig(data_dir=tmp_path, calendar=CalendarConfig(ics_url_env="MY_ICS"))
    cal = calendar_of(config, {"MY_ICS": URL})
    assert cal is not None and cal.url == URL
    assert cal.cache == tmp_path / "cache" / "calendar.ics"
    unset = calendar_of(config, {})
    assert unset is not None
    with pytest.raises(CalendarError, match="MY_ICS isn't set in .env"):
        unset.text()


def test_tool_lists_a_day_and_needs_a_yes_until_allowed(tmp_path: Path, monkeypatch) -> None:
    file = tmp_path / "export.ics"
    file.write_text(ics(LAB), encoding="utf-8")
    config = RosieConfig(data_dir=tmp_path, calendar=CalendarConfig(ics_file=file))
    monkeypatch.setattr("rosie.__main__.today_in", lambda config: date(2026, 12, 7))
    registry = build_registry(config)
    out = registry.call("calendar_events", {"day": "tomorrow"})
    assert out == "Calendar, Tue 08 Dec:\n- 10:00-11:00 DBMS lab (Block J, room 4)"
    assert registry.call("calendar_events", {}) == "Nothing on the calendar for Mon 07 Dec."
    tool = registry.get("calendar_events")
    # calendar.read isn't in permissions.yaml yet, so it's "ask" (fail closed).
    assert not SafetyGate(PermissionPolicy.load()).check(tool, {}).allowed
    assert SafetyGate(PermissionPolicy({"calendar.read": "allow"})).check(tool, {}).allowed


def test_recurring_times_keep_their_own_zone_across_dst() -> None:
    weekly = "SUMMARY:NY class\nDTSTART;TZID=America/New_York:20261026T090000\nRRULE:FREQ=WEEKLY"
    before = occurrences_on(parse_ics(ics(weekly), IST), date(2026, 10, 26), IST)[0]
    after = occurrences_on(parse_ics(ics(weekly), IST), date(2026, 11, 9), IST)[0]
    assert isinstance(before.start, datetime) and isinstance(after.start, datetime)
    assert (before.start.hour, before.start.minute) == (18, 30)  # EDT
    assert (after.start.hour, after.start.minute) == (19, 30)  # EST: 09:00 stays 09:00 in NY
