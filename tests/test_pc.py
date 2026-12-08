"""open_app: only allowlisted apps, started without a shell, always asking first."""

from __future__ import annotations

import sys
import time
from pathlib import Path

import pytest
from pydantic import ValidationError

from rosie.__main__ import build_registry
from rosie.agent import GateDecision
from rosie.config import RosieConfig
from rosie.pc import (
    AppLauncher,
    RunResult,
    Script,
    ScriptRunner,
    command_list,
    console_encoding,
    decode_output,
    find_program,
    register_app_tool,
    run_process,
    start_detached,
    tail,
)
from rosie.safety import PermissionPolicy, SafetyGate
from rosie.tools import ToolError, ToolRegistry

PYTHON = sys.executable


def recorder() -> tuple[list[list[str]], AppLauncher]:
    started: list[list[str]] = []
    apps = {"Python": PYTHON, "hello": [PYTHON, "-c", "print('hi')"]}
    return started, AppLauncher(apps, launch=started.append)


def test_command_list() -> None:
    assert command_list("notepad.exe") == ["notepad.exe"]
    assert command_list(["code.exe", "--new-window"]) == ["code.exe", "--new-window"]


def test_opens_by_name_case_insensitively_with_fixed_arguments() -> None:
    started, launcher = recorder()
    assert launcher.names() == ["hello", "python"]
    assert launcher.open(" PYTHON ") == "Opened python."
    assert launcher.open("hello") == "Opened hello."
    assert started == [[PYTHON], [PYTHON, "-c", "print('hi')"]]


@pytest.mark.parametrize("name", ["cmd", "powershell", "python; rm -rf /", PYTHON, ""])
def test_anything_not_listed_is_refused(name: str) -> None:
    started, launcher = recorder()
    with pytest.raises(ToolError, match="isn't in your apps list"):
        launcher.open(name)
    assert started == []


def test_missing_programs_are_explained(tmp_path: Path, monkeypatch) -> None:
    with pytest.raises(ToolError, match="doesn't exist"):
        find_program(str(tmp_path / "Code.exe"))
    monkeypatch.setattr("rosie.pc.shutil.which", lambda name: None)
    with pytest.raises(ToolError, match="isn't installed or isn't on PATH"):
        find_program("notepad.exe")
    monkeypatch.setattr("rosie.pc.shutil.which", lambda name: "C:/Windows/notepad.exe")
    assert find_program("notepad.exe") == "C:/Windows/notepad.exe"


def test_launch_errors_become_tool_errors() -> None:
    def refuse(argv: list[str]) -> None:
        raise PermissionError(13, "Access is denied")

    launcher = AppLauncher({"python": PYTHON}, launch=refuse)
    with pytest.raises(ToolError, match="couldn't start python: Access is denied"):
        launcher.open("python")


def test_start_detached_really_starts_a_program(tmp_path: Path) -> None:
    marker = tmp_path / "started.txt"
    start_detached([PYTHON, "-c", f"open({str(marker)!r}, 'w').write('ok')"])
    for _ in range(100):
        if marker.exists() and marker.read_text() == "ok":
            break
        time.sleep(0.05)
    assert marker.read_text() == "ok"


def test_tool_lists_names_as_enum_and_always_asks() -> None:
    _, launcher = recorder()
    registry = ToolRegistry()
    register_app_tool(registry, launcher)
    tool = registry.get("open_app")
    assert tool.tier == "system" and tool.action == "pc.open_app"
    assert tool.parameters["properties"]["name"]["enum"] == ["hello", "python"]
    with pytest.raises(ToolError, match="must be one of"):
        registry.call("open_app", {"name": "cmd"})

    asked: list[str] = []
    gate = SafetyGate(PermissionPolicy.load(), ask_user=lambda q: asked.append(q) or False)
    assert gate.check(tool, {"name": "python"}) == GateDecision(False, "the user said no")
    assert "open_app(name='python')" in asked[0]
    # Even if someone sets pc.open_app: allow, the "system" tier still asks.
    loose = SafetyGate(PermissionPolicy({"pc.open_app": "allow"}))
    assert not loose.check(tool, {"name": "python"}).allowed


def test_no_apps_means_no_tool(tmp_path: Path) -> None:
    assert "open_app" not in build_registry(RosieConfig(data_dir=tmp_path)).names()
    config = RosieConfig(data_dir=tmp_path, apps={"python": PYTHON})
    assert "open_app" in build_registry(config).names()


@pytest.mark.parametrize(
    "apps",
    [{"": "x.exe"}, {"Code": "a.exe", "code": "b.exe"}, {"x": ""}, {"x": []}, {"x": ["a", " "]}],
)
def test_config_rejects_bad_app_lists(tmp_path: Path, apps) -> None:
    with pytest.raises(ValidationError):
        RosieConfig(data_dir=tmp_path, apps=apps)


# ---- run_script ---------------------------------------------------------------------


def py(code: str, timeout_s: float = 30.0, cwd: Path | None = None) -> Script:
    return Script([PYTHON, "-c", code], cwd, timeout_s)


def test_run_process_collects_output_and_exit_code(tmp_path: Path) -> None:
    ok = run_process(
        py("import os,sys; print(os.getcwd()); print('warn', file=sys.stderr)", cwd=tmp_path)
    )
    assert ok.exit_code == 0
    lines = ok.output.splitlines()
    # stdout is buffered in a pipe and stderr isn't, so their order isn't fixed.
    assert sorted(lines, key=len)[0] == "warn"  # stderr comes back too
    assert Path(max(lines, key=len)).resolve() == tmp_path.resolve()
    assert run_process(py("raise SystemExit(3)")).exit_code == 3
    assert "é ✓" in run_process(py("import sys; sys.stdout.buffer.write('é ✓'.encode())")).output


def test_time_limit_stops_the_script_and_its_children() -> None:
    # The script starts a child that would hold the output pipe open for 60 s.
    code = (
        "import subprocess, sys, time;"
        "subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(60)']);"
        "print('started', flush=True); time.sleep(60)"
    )
    began = time.monotonic()
    result = run_process(py(code, timeout_s=2))
    assert result.exit_code is None
    assert "started" in result.output
    assert time.monotonic() - began < 20


def test_a_child_left_behind_does_not_hold_rosie_past_the_limit() -> None:
    # The script exits at once (exit 0) but leaves a child that would keep a pipe open
    # for 60 s. Rosie waits for the script, not the child, and reports its real exit.
    code = (
        "import subprocess, sys;"
        "subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(60)'],"
        " start_new_session=True);"
        "print('started', flush=True)"
    )
    began = time.monotonic()
    result = run_process(py(code, timeout_s=10))
    assert time.monotonic() - began < 8
    assert result.exit_code == 0
    assert "started" in result.output


def test_output_that_is_not_utf8_is_read_in_the_console_code_page() -> None:
    cp437 = "café ±".encode("cp437")
    assert decode_output(cp437, fallback="cp437") == "café ±"
    assert decode_output("नमस्ते ₹".encode()) == "नमस्ते ₹"  # valid UTF-8 always wins
    assert console_encoding()  # a codec Python knows, on every OS


def test_python_scripts_print_utf8_even_when_piped() -> None:
    result = run_process(py("print('₹ नमस्ते')"))
    assert "₹ नमस्ते" in result.output


def test_tail_keeps_the_end() -> None:
    assert tail("  short \n") == "short"
    long = "\n".join(f"line {n}" for n in range(1000))
    cut = tail(long, 50)
    assert cut.startswith("[... earlier output cut]\n") and cut.endswith("line 999")


def fake_runner(result: RunResult, ran: list[Script] | None = None, **scripts: Script):
    def run(script: Script) -> RunResult:
        if ran is not None:
            ran.append(script)
        return result

    return ScriptRunner(scripts or {"Backup": py("pass", timeout_s=5)}, run=run)


def test_runner_reports_ok_failure_and_timeout() -> None:
    ran: list[Script] = []
    ok = fake_runner(RunResult(0, "3 files copied\n", 1.24), ran)
    assert ok.start("backup") == "backup finished OK in 1.2 s.\n3 files copied"
    assert ran[0].command[0] == PYTHON and ran[0].timeout_s == 5
    bad = fake_runner(RunResult(2, "", 0.5))
    assert bad.start("backup") == "backup failed (exit code 2) after 0.5 s, no output."
    slow = fake_runner(RunResult(None, "half done", 5.0))
    assert slow.start("BACKUP") == "backup was stopped after its 5 s limit.\nhalf done"


@pytest.mark.parametrize("name", ["cmd", "backup && del *", ""])
def test_runner_refuses_unlisted_scripts(name: str) -> None:
    ran: list[Script] = []
    with pytest.raises(ToolError, match="isn't in your scripts list"):
        fake_runner(RunResult(0, "", 0), ran).start(name)
    assert ran == []


def test_runner_checks_folder_and_program(tmp_path: Path) -> None:
    runner = fake_runner(RunResult(0, "", 0), x=py("pass", cwd=tmp_path / "nope"))
    with pytest.raises(ToolError, match="doesn't exist"):
        runner.start("x")
    runner = fake_runner(RunResult(0, "", 0), x=Script([str(tmp_path / "gone.ps1")]))
    with pytest.raises(ToolError, match="doesn't exist"):
        runner.start("x")


def test_real_script_end_to_end_through_the_registry(tmp_path: Path) -> None:
    config = RosieConfig(
        data_dir=tmp_path,
        scripts={"hello": {"command": [PYTHON, "-c", "print('hi from script')"]}},
    )
    registry = build_registry(config)
    tool = registry.get("run_script")
    assert tool.tier == "system" and tool.action == "pc.run_script"
    assert tool.parameters["properties"]["name"]["enum"] == ["hello"]
    assert not SafetyGate(PermissionPolicy.load()).check(tool, {"name": "hello"}).allowed
    out = registry.call("run_script", {"name": "hello"})
    assert out.startswith("hello finished OK in ") and out.endswith("hi from script")
    assert "run_script" not in build_registry(RosieConfig(data_dir=tmp_path)).names()


@pytest.mark.parametrize(
    "scripts",
    [
        {"x": {"command": []}},
        {"x": {"command": [" "]}},
        {"x": {"command": ["a"], "timeout_s": 0}},
        {"A": {"command": ["a"]}, "a": {"command": ["b"]}},
    ],
)
def test_config_rejects_bad_scripts(tmp_path: Path, scripts) -> None:
    with pytest.raises(ValidationError):
        RosieConfig(data_dir=tmp_path, scripts=scripts)
