"""Tasks in rosie-vault/tasks/tasks.md, in the Obsidian Tasks plugin format:

    - [ ] Revise DBMS normal forms ⏫ 📅 2026-12-12 ^a1b2c3
    - [x] Pay hostel fee 📅 2026-11-20 ✅ 2026-11-19 ^0c4d5e

⏫ high, 🔼 medium, 🔽 low priority; 📅 due date; ➕ created; ✅ completed; ^id an
Obsidian block id. So the same file works in Obsidian (with or without that
plugin) and for Rosie. Lines without an id still count (id derived from text;
two lines with the same text get different ids, so completing ticks just one).

The file is also edited by hand in Obsidian, so reading is forgiving: a date that
doesn't exist (`📅 2026-02-30`) is left visible in the title instead of breaking
every task feature.
"""

from __future__ import annotations

import hashlib
import logging
import re
import secrets
from collections.abc import Callable
from dataclasses import dataclass, replace
from datetime import date, timedelta
from typing import Literal

from rosie.tools import Tool, ToolError, ToolRegistry
from rosie.vault_writer import VaultWriter

TASKS_FILE = "tasks/tasks.md"
Priority = Literal["high", "medium", "low"]
PRIORITY_EMOJI: dict[str, str] = {"high": "⏫", "medium": "🔼", "low": "🔽"}
_EMOJI_PRIORITY = {v: k for k, v in PRIORITY_EMOJI.items()}
_RANK = {"high": 0, "medium": 1, None: 2, "low": 3}

_LINE = re.compile(r"^- \[(?P<done>[ xX])\] (?P<body>.*?)(?: \^(?P<id>[0-9a-f]{6}))?\s*$")
_DUE = re.compile(r"\s*📅\s*(\d{4}-\d{2}-\d{2})")
_DONE = re.compile(r"\s*✅\s*(\d{4}-\d{2}-\d{2})")
_CREATED = re.compile(r"\s*➕\s*(\d{4}-\d{2}-\d{2})")
_PRIO = re.compile(r"\s*([⏫🔼🔽])")
_MARKERS = re.compile(r"[⏫🔼🔽📅✅➕]")
_WEEKDAYS = ["monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"]


log = logging.getLogger("rosie.tasks")


class TaskError(ValueError):
    """Unknown task id, empty title or a due date Rosie can't read."""


@dataclass(frozen=True)
class Task:
    id: str
    title: str
    due: date | None = None
    priority: Priority | None = None
    done: bool = False
    done_on: date | None = None  # empty if ticked by hand in Obsidian without a date
    created: date | None = None  # lets the morning brief spot tasks being avoided

    def line(self) -> str:
        parts = [f"- [{'x' if self.done else ' '}] {self.title}"]
        if self.priority:
            parts.append(PRIORITY_EMOJI[self.priority])
        if self.due:
            parts.append(f"📅 {self.due.isoformat()}")
        if self.created:
            parts.append(f"➕ {self.created.isoformat()}")
        if self.done_on:
            parts.append(f"✅ {self.done_on.isoformat()}")
        parts.append(f"^{self.id}")
        return " ".join(parts)

    def show(self, today: date) -> str:
        bits = [f"[{self.id}]", self.title]
        if self.priority:
            bits.append(f"({self.priority})")
        if self.due:
            late = " OVERDUE" if not self.done and self.due < today else ""
            bits.append(f"due {self.due:%a %d %b}{late}")
        if self.done:
            bits.append(f"done {self.done_on:%d %b}" if self.done_on else "done")
        return " ".join(bits)


def parse_due(text: str, today: date) -> date:
    """'2026-12-12', 'today', 'tomorrow', 'friday' (next one), 'in 3 days', 'next week'."""
    t = text.strip().lower()
    if t == "today":
        return today
    if t == "tomorrow":
        return today + timedelta(days=1)
    if t == "next week":
        return today + timedelta(days=7)
    if m := re.fullmatch(r"in (\d+) days?", t):
        return today + timedelta(days=int(m[1]))
    if t.removeprefix("next ") in _WEEKDAYS:
        ahead = (_WEEKDAYS.index(t.removeprefix("next ")) - today.weekday()) % 7 or 7
        return today + timedelta(days=ahead)
    try:
        return date.fromisoformat(t)
    except ValueError:
        raise TaskError(f"can't read due date '{text}'; use YYYY-MM-DD or 'tomorrow'") from None


def _take_date(pattern: re.Pattern[str], body: str) -> tuple[date | None, str]:
    """The marker's date and the body without it. A date that doesn't exist stays put."""
    m = pattern.search(body)
    if not m:
        return None, body
    try:
        value = date.fromisoformat(m[1])
    except ValueError:
        log.warning("task line has an impossible date %r; left in the title", m[1])
        return None, body
    return value, pattern.sub("", body)


def _derived_id(title: str, copy: int = 0) -> str:
    text = title if copy == 0 else f"{title}#{copy}"
    return hashlib.sha1(text.encode()).hexdigest()[:6]


def parse_line(line: str) -> Task | None:
    m = _LINE.match(line)
    if not m:
        return None
    body = m["body"]
    due, body = _take_date(_DUE, body)
    done_on, body = _take_date(_DONE, body)
    created, body = _take_date(_CREATED, body)
    prio = _PRIO.search(body)
    body = _PRIO.sub("", body)
    title = " ".join(body.split())
    return Task(
        id=m["id"] or _derived_id(title),
        title=title,
        due=due,
        priority=_EMOJI_PRIORITY.get(prio[1]) if prio else None,  # type: ignore[arg-type]
        done=m["done"] in "xX",
        done_on=done_on,
        created=created,
    )


class TaskStore:
    def __init__(self, writer: VaultWriter, today: Callable[[], date] = date.today) -> None:
        self.writer = writer
        self.today = today

    def _lines(self) -> list[str]:
        path = self.writer.root / TASKS_FILE
        return path.read_text(encoding="utf-8").splitlines() if path.is_file() else []

    def _parsed(self, lines: list[str] | None = None) -> list[tuple[int, Task]]:
        """(line number, task) for every task line, each with an id no other line has."""
        found: list[tuple[int, Task]] = []
        seen: set[str] = set()
        for number, line in enumerate(self._lines() if lines is None else lines):
            task = parse_line(line)
            if task is None:
                continue
            copy = 0
            while task.id in seen:  # same text twice, or a ^id pasted twice
                copy += 1
                task = replace(task, id=_derived_id(task.title, copy))
            seen.add(task.id)
            found.append((number, task))
        return found

    def all(self) -> list[Task]:
        return [task for _, task in self._parsed()]

    def get(self, task_id: str) -> Task:
        for task in self.all():
            if task.id == task_id:
                return task
        raise TaskError(f"no task with id {task_id}")

    def add(self, title: str, due: str | None = None, priority: Priority | None = None) -> Task:
        # Marker emoji typed in the title would be read back as a fake due date or priority.
        title = " ".join(_MARKERS.sub(" ", title).split())
        if not title:
            raise TaskError("a task needs a title")
        if priority is not None and priority not in PRIORITY_EMOJI:
            raise TaskError("priority must be high, medium or low")
        due_date = parse_due(due, self.today()) if due else None
        with self.writer.locked(TASKS_FILE):
            taken = {t.id for t in self.all()}
            new_id = secrets.token_hex(3)
            while new_id in taken:
                new_id = secrets.token_hex(3)
            task = Task(new_id, title, due_date, priority, created=self.today())
            lines = self._lines() or ["# tasks", ""]
            lines.append(task.line())
            self.writer.write(TASKS_FILE, "\n".join(lines) + "\n")
        return task

    def complete(self, task_id: str) -> Task:
        with self.writer.locked(TASKS_FILE):
            lines = self._lines()
            match = next(((n, t) for n, t in self._parsed(lines) if t.id == task_id), None)
            if match is None:
                raise TaskError(f"no task with id {task_id}")
            number, task = match
            if task.done:
                return task
            finished = replace(task, done=True, done_on=self.today())
            lines[number] = finished.line()  # only this line, and it now carries its own ^id
            self.writer.write(TASKS_FILE, "\n".join(lines) + "\n")
        return finished

    def open_tasks(self) -> list[Task]:
        """Open tasks, most urgent first: by due date (none last), then priority."""
        return sorted(
            (t for t in self.all() if not t.done),
            key=lambda t: (t.due or date.max, _RANK[t.priority]),
        )

    def overdue(self) -> list[Task]:
        today = self.today()
        return [t for t in self.open_tasks() if t.due and t.due < today]


def register_task_tools(registry: ToolRegistry, store: TaskStore) -> None:
    """All three use the "tasks.manage" permission, which the owner set to allow."""

    def guarded(fn):
        def run(**kwargs):
            try:
                return fn(**kwargs)
            except TaskError as exc:
                raise ToolError(str(exc)) from None

        return run

    def list_tasks(status: str = "open") -> str:
        today = store.today()
        if status == "open":
            tasks = store.open_tasks()
        elif status == "overdue":
            tasks = store.overdue()
        else:
            tasks = [t for t in store.all() if t.done]
        return "\n".join(t.show(today) for t in tasks) or f"no {status} tasks"

    registry.register(
        Tool(
            "add_task",
            "Add a task to the user's list",
            guarded(
                lambda title, due=None, priority=None: store.add(title, due, priority).show(
                    store.today()
                )
            ),
            "personal",
            {
                "type": "object",
                "properties": {
                    "title": {"type": "string"},
                    "due": {"type": "string", "description": "YYYY-MM-DD, today, tomorrow, friday"},
                    "priority": {"type": "string", "enum": ["high", "medium", "low"]},
                },
                "required": ["title"],
            },
            action="tasks.manage",
        )
    )
    registry.register(
        Tool(
            "list_tasks",
            "List the user's tasks, most urgent first",
            list_tasks,
            "read",
            {
                "type": "object",
                "properties": {"status": {"type": "string", "enum": ["open", "overdue", "done"]}},
            },
            action="tasks.manage",
        )
    )
    registry.register(
        Tool(
            "complete_task",
            "Mark a task as done",
            guarded(lambda id: store.complete(id).show(store.today())),
            "personal",
            {"type": "object", "properties": {"id": {"type": "string"}}, "required": ["id"]},
            action="tasks.manage",
        )
    )
