"""Persisted scheduler: jobs in SQLite, run by a simple tick loop.

Rules (see docs/decisions/0002-own-scheduler.md):

    once                     run at `at`, then the job is removed
    daily@07:30              every day at 07:30 local time
    weekly:mon,wed,fri@18:00 those weekdays at 18:00
    every:90m                every 90 minutes

Times are stored in UTC and recurrence is computed in the user's zone (IST).
Missed runs (laptop off) are merged: the job runs once, then moves to its next
future time. A handler that crashes is logged and the job still moves on, so one
bad job can't block the others.

Several Rosie processes may share one database (`rosie serve` and `rosie telegram`
at the same time). So a due job is *claimed* before it runs: one UPDATE moves its
`next_run` on, and only the process whose UPDATE changed the row runs the job.
A one-off job is not deleted when claimed but leased for `LEASE`; it is deleted
after its handler returns. If the process dies mid-run, the job runs again later.
"""

from __future__ import annotations

import json
import logging
import re
import sqlite3
import threading
import uuid
from collections.abc import Callable
from contextlib import closing
from dataclasses import dataclass
from datetime import UTC, datetime, time, timedelta
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

log = logging.getLogger("rosie.scheduler")

DAYS = ["mon", "tue", "wed", "thu", "fri", "sat", "sun"]
_DAILY = re.compile(r"daily@(\d{1,2}):(\d{2})")
_WEEKLY = re.compile(r"weekly:([a-z,]+)@(\d{1,2}):(\d{2})")
_EVERY = re.compile(r"every:(\d+)m")

Handler = Callable[["Job"], None]
LEASE = timedelta(minutes=5)  # a claimed one-off job runs again if not finished by then


class ScheduleError(ValueError):
    """A rule or time Rosie can't schedule."""


@dataclass(frozen=True)
class Job:
    id: str
    kind: str  # which handler runs it, e.g. "reminder"
    rule: str
    next_run: datetime  # UTC
    payload: dict[str, Any]


def _clock(h: str, m: str) -> time:
    hour, minute = int(h), int(m)
    if hour > 23 or minute > 59:
        raise ScheduleError(f"bad time {h}:{m}")
    return time(hour, minute)


def validate_rule(rule: str) -> None:
    if rule == "once":
        return
    if m := _DAILY.fullmatch(rule):
        _clock(m[1], m[2])
        return
    if m := _EVERY.fullmatch(rule):
        if int(m[1]) < 1:
            raise ScheduleError("every:Nm needs N >= 1")
        return
    if m := _WEEKLY.fullmatch(rule):
        if any(d not in DAYS for d in m[1].split(",")):
            raise ScheduleError(f"weekdays must be from {','.join(DAYS)}")
        _clock(m[2], m[3])
        return
    raise ScheduleError(
        f"unknown rule '{rule}' (once, daily@HH:MM, weekly:mon,fri@HH:MM, every:Nm)"
    )


def _utc(moment: datetime) -> datetime:
    """UTC, whole seconds: stored as text, so sorting the text sorts by time."""
    return moment.astimezone(UTC).replace(microsecond=0)


def next_after(rule: str, after: datetime, zone: ZoneInfo) -> datetime | None:
    """The first time strictly after `after` (UTC) that matches the rule, in UTC."""
    if rule == "once":
        return None
    if m := _EVERY.fullmatch(rule):
        return after + timedelta(minutes=int(m[1]))
    local = after.astimezone(zone)
    if m := _DAILY.fullmatch(rule):
        days, at = set(range(7)), _clock(m[1], m[2])
    elif m := _WEEKLY.fullmatch(rule):
        days, at = {DAYS.index(d) for d in m[1].split(",")}, _clock(m[2], m[3])
    else:
        raise ScheduleError(f"unknown rule '{rule}'")
    for offset in range(8):
        day = local.date() + timedelta(days=offset)
        candidate = datetime.combine(day, at, tzinfo=zone)
        # Compare in UTC: two times in the same zone compare by wall clock in Python,
        # which picks a time already past when clocks go back (DST zones).
        if day.weekday() in days and candidate.astimezone(UTC) > after.astimezone(UTC):
            return candidate.astimezone(UTC)
    raise ScheduleError(f"no next time for '{rule}'")  # pragma: no cover


class Scheduler:
    def __init__(
        self,
        db_path: Path,
        timezone: str = "Asia/Kolkata",
        now: Callable[[], datetime] = lambda: datetime.now(UTC),
    ) -> None:
        self.db_path = db_path
        self.zone = ZoneInfo(timezone)
        self.now = now
        self.handlers: dict[str, Handler] = {}
        with closing(self._connect()) as db, db:
            db.execute(
                "CREATE TABLE IF NOT EXISTS jobs (id TEXT PRIMARY KEY, kind TEXT, rule TEXT, "
                "next_run TEXT, payload TEXT)"
            )

    def _connect(self) -> sqlite3.Connection:
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        # Another Rosie process may be writing: wait for its lock instead of failing.
        return sqlite3.connect(self.db_path, timeout=30)

    def on(self, kind: str, handler: Handler) -> None:
        self.handlers[kind] = handler

    def add(
        self,
        kind: str,
        rule: str = "once",
        at: datetime | None = None,
        payload: dict[str, Any] | None = None,
    ) -> Job:
        """Schedule a job. `at` is required for "once"; otherwise it defaults to the next match."""
        validate_rule(rule)
        if at is not None and at.tzinfo is None:
            raise ScheduleError("times must be timezone-aware")
        if at is None:
            if rule == "once":
                raise ScheduleError("a one-off job needs a time")
            at = next_after(rule, self.now(), self.zone)
        job = Job(uuid.uuid4().hex[:8], kind, rule, _utc(at), payload or {})
        with closing(self._connect()) as db, db:
            db.execute(
                "INSERT INTO jobs VALUES (?, ?, ?, ?, ?)",
                (job.id, kind, rule, job.next_run.isoformat(), json.dumps(job.payload)),
            )
        return job

    def ensure_daily(self, kind: str, at: str) -> Job:
        """Exactly one daily job of this kind at HH:MM (safe to call on every start)."""
        rule = f"daily@{at}"
        existing = [j for j in self.jobs() if j.kind == kind]
        if [j.rule for j in existing] == [rule]:
            return existing[0]
        for job in existing:
            self.cancel(job.id)
        return self.add(kind, rule)

    def drop(self, kind: str) -> int:
        """Remove every job of this kind (e.g. when another machine owns the brief)."""
        return sum(self.cancel(job.id) for job in self.jobs() if job.kind == kind)

    def jobs(self) -> list[Job]:
        with closing(self._connect()) as db:
            rows = db.execute("SELECT * FROM jobs ORDER BY next_run").fetchall()
        return [Job(i, k, r, datetime.fromisoformat(n), json.loads(p)) for i, k, r, n, p in rows]

    def get(self, job_id: str) -> Job | None:
        return next((j for j in self.jobs() if j.id == job_id), None)

    def cancel(self, job_id: str) -> bool:
        with closing(self._connect()) as db, db:
            return db.execute("DELETE FROM jobs WHERE id = ?", (job_id,)).rowcount > 0

    def reschedule(self, job_id: str, at: datetime) -> None:
        with closing(self._connect()) as db, db:
            db.execute(
                "UPDATE jobs SET next_run = ? WHERE id = ?",
                (_utc(at).isoformat(), job_id),
            )

    def _claim(self, job: Job, until: datetime) -> bool:
        """Move a due job to `until`, only if nobody else moved it first. True if we won."""
        with closing(self._connect()) as db, db:
            changed = db.execute(
                "UPDATE jobs SET next_run = ? WHERE id = ? AND next_run = ?",
                (_utc(until).isoformat(), job.id, job.next_run.isoformat()),
            ).rowcount
        return changed == 1

    def run_pending(self) -> list[Job]:
        """Run every job that is due now. Returns the jobs that ran."""
        now = self.now()
        ran = []
        for job in self.jobs():
            if job.next_run > now:
                break  # sorted by time: nothing later is due
            handler = self.handlers.get(job.kind)
            if handler is None:
                log.error("no handler for job kind %r; leaving job %s", job.kind, job.id)
                continue
            following = next_after(job.rule, now, self.zone)
            claimed_until = _utc(following if following is not None else now + LEASE)
            if not self._claim(job, claimed_until):
                continue  # another Rosie process took it
            try:
                handler(job)
            except Exception:
                log.exception("job %s (%s) failed", job.id, job.kind)
            ran.append(job)
            if following is None:
                # One-off: done, unless the handler moved it itself (e.g. snooze).
                with closing(self._connect()) as db, db:
                    db.execute(
                        "DELETE FROM jobs WHERE id = ? AND next_run = ?",
                        (job.id, claimed_until.isoformat()),
                    )
        return ran

    def run_forever(self, stop: threading.Event, every_s: float = 20.0) -> None:
        """Tick until `stop` is set. Used by the long-running Rosie process.

        A failing tick (say the database is locked by another process for too long)
        is logged and retried next tick, so reminders never stop for good.
        """
        while not stop.is_set():
            try:
                self.run_pending()
            except Exception:
                log.exception("scheduler tick failed; trying again in %ss", every_s)
            stop.wait(every_s)
