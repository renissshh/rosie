"""Rosie's hands on the PC: open the apps and run the scripts you list in rosie.yaml,
and nothing else.

    apps:
      vscode: "C:/Users/renis/AppData/Local/Programs/Microsoft VS Code/Code.exe"
      notepad: notepad.exe
      obsidian: ["C:/Users/renis/AppData/Local/Programs/Obsidian/Obsidian.exe"]
    scripts:
      backup-notes:
        command: ["powershell", "-NoProfile", "-File", "D:/Rosie/scripts/backup.ps1"]
        timeout_s: 120

How it stays safe (docs/HANDS.md):
- Allowlist only. The model picks a *name* from your list (the tool's schema lists them
  as an enum); it never gives a path, a command or arguments.
- Scripts run with a time limit (killed when it passes) and only the end of their
  output comes back, so a stuck or chatty script can't hang or flood Rosie.
- No shell. The program is started directly with its argument list, so nothing in a name
  can be read as a command.
- Asks first. The tools' tier is "system" and `pc.open_app` / `pc.run_script` are "ask" in
  config/permissions.yaml, so you say yes every time (and "system" can never be lowered
  to "allow" by editing the YAML).
- With nothing listed, the tool isn't offered to the model at all.
"""

from __future__ import annotations

import codecs
import contextlib
import locale
import os
import shutil
import signal
import subprocess
import sys
import tempfile
import time
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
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


# ---- scripts ------------------------------------------------------------------------

MAX_OUTPUT_CHARS = 3_000  # the end of the output is what usually matters


@dataclass(frozen=True)
class Script:
    command: list[str]
    cwd: Path | None = None
    timeout_s: float = 60.0


@dataclass(frozen=True)
class RunResult:
    exit_code: int | None  # None: stopped at the time limit
    output: str
    seconds: float


def kill_tree(process: subprocess.Popen) -> None:
    """Stop a script and everything it started (best effort).

    taskkill /T only finds children while their parent is alive, and a child can leave
    the script's process group, so this can miss some. That is why run_process never
    waits for children: it waits for the script itself and reads output from a file.
    """
    if sys.platform == "win32":
        subprocess.run(
            ["taskkill", "/F", "/T", "/PID", str(process.pid)],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            check=False,
        )
    else:
        with contextlib.suppress(ProcessLookupError):
            os.killpg(process.pid, signal.SIGKILL)  # the script leads its own group
    process.kill()


KILL_GRACE_S = 5.0  # how long to wait for a killed script to actually go


def run_process(script: Script) -> RunResult:
    """Run without a shell, collect stdout and stderr together, stop at the time limit.

    Output goes to a temporary file, not a pipe. With a pipe, reading the output waits
    until *every* process holding it has exited, so a script that exits but leaves a
    child behind (a .bat that starts a program) would hang Rosie with no time limit.
    With a file, Rosie waits for the script only, then reads whatever was written.
    """
    started = time.monotonic()
    kwargs: dict = {}
    if sys.platform == "win32":
        kwargs["creationflags"] = subprocess.CREATE_NEW_PROCESS_GROUP  # type: ignore[attr-defined]
    else:
        kwargs["start_new_session"] = True
    with tempfile.TemporaryFile() as out:
        process = subprocess.Popen(  # argv comes only from the user's own allowlist
            script.command,
            cwd=script.cwd,
            stdin=subprocess.DEVNULL,
            stdout=out,
            stderr=subprocess.STDOUT,
            # Python scripts print UTF-8 instead of the ANSI code page when piped.
            env={**os.environ, "PYTHONIOENCODING": "utf-8"},
            **kwargs,
        )
        try:
            exit_code: int | None = process.wait(timeout=script.timeout_s)
        except subprocess.TimeoutExpired:
            kill_tree(process)
            with contextlib.suppress(subprocess.TimeoutExpired):
                process.wait(timeout=KILL_GRACE_S)
            exit_code = None
        out.seek(0)
        output = decode_output(out.read())
    return RunResult(exit_code, output, time.monotonic() - started)


def console_encoding() -> str:
    """The code page Windows console programs write when their output isn't a console.

    cmd and Windows PowerShell 5.1 write the OEM code page (cp437 on an English or Indian
    Windows), not UTF-8, so "café" from a .ps1 would otherwise come back as "caf?"."""
    if sys.platform == "win32":
        import ctypes

        name = f"cp{ctypes.windll.kernel32.GetOEMCP()}"  # type: ignore[attr-defined]
    else:
        name = locale.getpreferredencoding(False)
    try:
        return codecs.lookup(name).name
    except LookupError:
        return "utf-8"


def decode_output(data: bytes, fallback: str | None = None) -> str:
    """Script output as text: UTF-8 when it is valid UTF-8, else the console code page."""
    try:
        return data.decode("utf-8")
    except UnicodeDecodeError:
        return data.decode(fallback or console_encoding(), errors="replace")


def tail(text: str, limit: int = MAX_OUTPUT_CHARS) -> str:
    text = text.strip()
    if len(text) <= limit:
        return text
    return "[... earlier output cut]\n" + text[-limit:]


class ScriptRunner:
    def __init__(
        self, scripts: Mapping[str, Script], run: Callable[[Script], RunResult] = run_process
    ):
        self.scripts = {name.strip().lower(): s for name, s in scripts.items()}
        self.run = run

    def names(self) -> list[str]:
        return sorted(self.scripts)

    def start(self, name: str) -> str:
        key = name.strip().lower()
        if key not in self.scripts:
            allowed = ", ".join(self.names()) or "none"
            raise ToolError(f"'{name}' isn't in your scripts list (rosie.yaml). Allowed: {allowed}")
        script = self.scripts[key]
        program, *args = script.command
        if script.cwd is not None and not script.cwd.is_dir():
            raise ToolError(f"{key}: folder {script.cwd} doesn't exist; fix it in rosie.yaml")
        resolved = Script([find_program(program), *args], script.cwd, script.timeout_s)
        try:
            result = self.run(resolved)
        except OSError as exc:
            raise ToolError(f"couldn't start {key}: {exc.strerror or exc}") from exc
        if result.exit_code is None:
            status = f"{key} was stopped after its {script.timeout_s:g} s limit"
        elif result.exit_code == 0:
            status = f"{key} finished OK in {result.seconds:.1f} s"
        else:
            status = f"{key} failed (exit code {result.exit_code}) after {result.seconds:.1f} s"
        output = tail(result.output)
        return f"{status}.\n{output}" if output else f"{status}, no output."


def register_script_tool(registry: ToolRegistry, runner: ScriptRunner) -> None:
    names = runner.names()
    if not names:
        return

    @registry.tool(
        "run_script",
        "Run one of the user's allowlisted scripts on this PC and report its result "
        "(asks the user first).",
        tier="system",
        action="pc.run_script",
        parameters={
            "type": "object",
            "properties": {
                "name": {"type": "string", "enum": names, "description": "Which script to run"}
            },
            "required": ["name"],
        },
    )
    def _run_script(name: str) -> str:
        return runner.start(name)
