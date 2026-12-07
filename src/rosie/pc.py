"""Rosie's hands on the PC: open the apps you list in rosie.yaml, and nothing else.

    apps:
      vscode: "C:/Users/renis/AppData/Local/Programs/Microsoft VS Code/Code.exe"
      notepad: notepad.exe
      obsidian: ["C:/Users/renis/AppData/Local/Programs/Obsidian/Obsidian.exe"]

How it stays safe (docs/HANDS.md):
- Allowlist only. The model picks a *name* from your list (the tool's schema lists them
  as an enum); it never gives a path, a command or arguments.
- No shell. The program is started directly with its argument list, so nothing in a name
  can be read as a command.
- Asks first. The tool's tier is "system" and its action `pc.open_app` is "ask" in
  config/permissions.yaml, so you say yes every time (and "system" can never be lowered
  to "allow" by editing the YAML).
- With no apps listed, the tool isn't offered to the model at all.
"""

from __future__ import annotations

import shutil
import subprocess
import sys
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path

from rosie.tools import ToolError, ToolRegistry

Launch = Callable[[list[str]], None]


def command_list(value: str | Sequence[str]) -> list[str]:
    """rosie.yaml allows a single path or [program, arg, ...]; always give a list."""
    return [value] if isinstance(value, str) else list(value)


def find_program(program: str) -> str:
    """An absolute path to the program, or a ToolError saying it isn't there."""
    path = Path(program)
    if path.is_absolute() or len(path.parts) > 1:
        if path.is_file():
            return str(path)
        raise ToolError(f"'{program}' doesn't exist; fix the path in rosie.yaml")
    found = shutil.which(program)
    if found is None:
        raise ToolError(f"'{program}' isn't installed or isn't on PATH; fix it in rosie.yaml")
    return found


def start_detached(argv: list[str]) -> None:
    """Start a program that keeps running after Rosie exits, with no console of its own."""
    kwargs: dict = {
        "stdin": subprocess.DEVNULL,
        "stdout": subprocess.DEVNULL,
        "stderr": subprocess.DEVNULL,
        "close_fds": True,
    }
    if sys.platform == "win32":
        kwargs["creationflags"] = (
            subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP  # type: ignore[attr-defined]
        )
    else:
        kwargs["start_new_session"] = True
    subprocess.Popen(argv, **kwargs)  # argv comes only from the user's own allowlist


class AppLauncher:
    def __init__(self, apps: Mapping[str, str | Sequence[str]], launch: Launch = start_detached):
        self.apps = {name.strip().lower(): command_list(cmd) for name, cmd in apps.items()}
        self.launch = launch

    def names(self) -> list[str]:
        return sorted(self.apps)

    def open(self, name: str) -> str:
        key = name.strip().lower()
        if key not in self.apps:
            allowed = ", ".join(self.names()) or "none"
            raise ToolError(f"'{name}' isn't in your apps list (rosie.yaml). Allowed: {allowed}")
        program, *args = self.apps[key]
        argv = [find_program(program), *args]
        try:
            self.launch(argv)
        except OSError as exc:
            raise ToolError(f"couldn't start {key}: {exc.strerror or exc}") from exc
        return f"Opened {key}."


def register_app_tool(registry: ToolRegistry, launcher: AppLauncher) -> None:
    names = launcher.names()
    if not names:
        return  # nothing allowlisted: don't offer the tool at all

    @registry.tool(
        "open_app",
        "Open one of the user's allowlisted apps on this PC (asks the user first).",
        tier="system",
        action="pc.open_app",
        parameters={
            "type": "object",
            "properties": {
                "name": {"type": "string", "enum": names, "description": "Which app to open"}
            },
            "required": ["name"],
        },
    )
    def _open_app(name: str) -> str:
        return launcher.open(name)
