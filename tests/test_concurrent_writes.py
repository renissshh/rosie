"""Telegram, the scheduler and the orb write to the same notes from different threads.
Every read-modify-write holds the note's lock, so no line is ever lost."""

import threading
from datetime import date

from rosie.memory import FactStore
from rosie.tasks import TaskStore
from rosie.vault_writer import VaultWriter

THREADS, EACH = 8, 15


def hammer(work):
    errors = []

    def run(n):
        try:
            for i in range(EACH):
                work(n, i)
        except Exception as exc:  # pragma: no cover - only on failure
            errors.append(exc)

    threads = [threading.Thread(target=run, args=(n,)) for n in range(THREADS)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert errors == []


def test_parallel_appends_keep_every_line(tmp_path):
    writer = VaultWriter(tmp_path / "rosie-vault")
    hammer(lambda n, i: writer.append("daily/2026-12-09.md", f"- t{n} line {i}\n"))
    lines = writer.read("daily/2026-12-09.md").splitlines()
    assert len(lines) == THREADS * EACH


def test_parallel_task_adds_and_completes_keep_every_task(tmp_path):
    store = TaskStore(VaultWriter(tmp_path / "rosie-vault"), today=lambda: date(2026, 12, 9))

    def add_then_complete(n, i):
        task = store.add(f"task {n}-{i}")
        if i % 3 == 0:
            store.complete(task.id)

    hammer(add_then_complete)
    tasks = store.all()
    assert len(tasks) == THREADS * EACH
    assert sum(t.done for t in tasks) == THREADS * len(range(0, EACH, 3))


def test_search_during_rebuilds_never_fails(tmp_path):
    facts = FactStore(VaultWriter(tmp_path / "rosie-vault"), tmp_path / "index" / "facts.db")
    facts.remember("DBMS exam on Dec 18", "study")

    def work(n, i):
        if n % 2:
            facts.remember(f"fact {n}-{i} about DBMS", "study")
        else:
            facts.search("DBMS exam")

    hammer(work)
    assert len(facts.all()) == 1 + (THREADS // 2) * EACH
