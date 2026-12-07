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
from rosie.pc import AppLauncher, command_list, find_program, register_app_tool, start_detached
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
