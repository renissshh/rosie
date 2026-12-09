"""The only code in Rosie allowed to write notes, and it can only write in rosie-vault.

Every path goes through `VaultWriter.resolve`, which refuses:
- absolute paths, drive letters (C:...) and UNC paths (\\\\server\\share)
- anything that resolves outside the vault, including via `..` or a symlink
- the vault's .git folder (in any case: `.GIT` is the same folder on Windows)
- names Windows treats specially: `a:b` (a hidden data stream), `CON`/`NUL`/`COM1`
  (devices), and names ending in a dot or space (Windows silently drops those,
  so `.git./x.md` would land in `.git`)
- anything that isn't a markdown note
- anything inside a forbidden folder (the user's own vault), as a second guard
  on top of the config check that keeps the two vaults apart

Writes are atomic (temp file + rename), so a crash never leaves half a note.
Read-modify-write (append, ticking a task, editing a fact) holds a per-file lock,
so the Telegram thread, the scheduler and the orb can't overwrite each other's
lines. The lock is per process; the scheduler already makes sure two Rosie
processes don't run the same job.
"""

from __future__ import annotations

import os
import tempfile
import threading
from collections.abc import Iterable, Iterator
from contextlib import contextmanager
from pathlib import Path, PurePosixPath, PureWindowsPath

# Device names Windows reserves in every folder, with any extension ("con.md" too).
RESERVED_NAMES = frozenset(
    ["con", "prn", "aux", "nul"] + [f"{p}{n}" for p in ("com", "lpt") for n in range(1, 10)]
)


def windows_name_problem(name: str) -> str | None:
    """Why this one path part is unsafe on Windows, or None if it is fine."""
    if ":" in name:
        return "':' is not allowed (on Windows it opens a hidden data stream)"
    if name not in {".", ".."} and name != name.rstrip(". "):
        return "a name can't end with a dot or a space"
    if name.split(".")[0].strip().lower() in RESERVED_NAMES:
        return f"'{name}' is a reserved device name on Windows"
    return None


_LOCKS: dict[str, threading.RLock] = {}
_LOCKS_GUARD = threading.Lock()


def _lock_for(path: Path) -> threading.RLock:
    key = os.path.normcase(os.path.normpath(path))  # Windows: Tasks.md and tasks.md match
    with _LOCKS_GUARD:
        return _LOCKS.setdefault(key, threading.RLock())


def without_long_prefix(path: str) -> str:
    r"""'\\?\C:\x' -> 'C:\x'. Windows can return the long-path form while a file is
    being replaced (by another thread, an antivirus or Obsidian); compared with the
    vault root, it would look like a path outside the vault."""
    prefix = "\\\\?\\"
    if path.startswith(prefix) and not path[len(prefix) :].upper().startswith("UNC\\"):
        return path[len(prefix) :]
    return path


class VaultPathError(ValueError):
    """A write was refused because the path is not a note inside rosie-vault."""


class VaultWriter:
    def __init__(self, root: Path, forbidden: Iterable[Path] = ()) -> None:
        self.root = Path(without_long_prefix(str(root.resolve())))
        self.forbidden = [p.resolve() for p in forbidden]

    def resolve(self, rel: str) -> Path:
        text = rel.strip().replace("\\", "/")
        win = PureWindowsPath(text)
        if not text or text.startswith("/") or win.drive or win.is_absolute():
            raise VaultPathError(f"'{rel}' must be a path inside rosie-vault")
        for name in PurePosixPath(text).parts:
            if problem := windows_name_problem(name):
                raise VaultPathError(f"'{rel}': {problem}")
        target = Path(without_long_prefix(str((self.root / text).resolve())))
        if not target.is_relative_to(self.root) or target == self.root:
            raise VaultPathError(f"'{rel}' is outside rosie-vault")
        parts = target.relative_to(self.root).parts
        if parts and parts[0].lower() == ".git":
            raise VaultPathError("rosie-vault's .git folder is off limits")
        if target.suffix.lower() != ".md":
            raise VaultPathError(f"'{rel}' is not a markdown note")
        for folder in self.forbidden:
            if target.is_relative_to(folder):
                raise VaultPathError(f"'{rel}' is inside your own vault, which is read only")
        return target

    @contextmanager
    def locked(self, rel: str) -> Iterator[Path]:
        """Hold this note's lock while you read it, change it and write it back."""
        # Lock first, resolve second: resolving a file while another thread replaces it
        # is exactly the moment Windows answers with an odd form of the path.
        with _lock_for(self.root / rel.strip().replace("\\", "/")):
            yield self.resolve(rel)

    def write(self, rel: str, text: str) -> Path:
        target = self.resolve(rel)
        target.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp = tempfile.mkstemp(dir=target.parent, prefix=".tmp-", suffix=".md")
        try:
            with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as f:
                f.write(text)
            os.replace(tmp, target)
        except BaseException:
            Path(tmp).unlink(missing_ok=True)
            raise
        return target

    def append(self, rel: str, text: str) -> Path:
        with self.locked(rel) as target:
            existing = target.read_text(encoding="utf-8") if target.exists() else ""
            if existing and not existing.endswith("\n"):
                existing += "\n"
            return self.write(rel, existing + text)

    def read(self, rel: str) -> str:
        return self.resolve(rel).read_text(encoding="utf-8")

    def delete(self, rel: str) -> bool:
        """Delete one of Rosie's notes (recoverable from git history). False if missing."""
        target = self.resolve(rel)
        if not target.is_file():
            return False
        target.unlink()
        return True
