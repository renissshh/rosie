"""`rosie doctor`: checks the setup from docs/SETUP-WINDOWS.md, one line per check.

    [ok]   Python 3.12
    [fail] Ollama: not reachable at http://localhost:11434/v1 (run `ollama serve`)
    [fail] Apps: vscode -> C:/.../Code.exe doesn't exist

Rosie's hands (docs/HANDS.md) are checked too: listed apps and scripts must exist, and
the calendar must be set up. `rosie doctor` (online) also tries the web search and the
calendar download; the orb's health check runs the same list offline, so it never
contacts the internet on its own.

Exit code 0 if nothing failed (warnings are fine), 1 otherwise. It never prints
secret values, only whether the named environment variable is set.
"""

from __future__ import annotations

import os
import sys
import uuid
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Literal

import httpx

from rosie.config import LLMConfig, RosieConfig
from rosie.ical import CalendarError, calendar_of
from rosie.pc import command_list, find_program
from rosie.safety import DEFAULT_POLICY_PATH, PermissionPolicy
from rosie.tools import ToolError

Status = Literal["ok", "warn", "fail"]


@dataclass(frozen=True)
class Check:
    name: str
    status: Status
    detail: str

    def line(self) -> str:
        return f"[{self.status}]".ljust(7) + f"{self.name}: {self.detail}"


def check_python(version: tuple[int, int] = sys.version_info[:2]) -> Check:
    text = f"{version[0]}.{version[1]}"
    if version >= (3, 11):
        return Check("Python", "ok", text)
    return Check("Python", "fail", f"{text} is too old; install Python 3.12")


def check_data_dir(config: RosieConfig) -> Check:
    try:
        config.data_dir.mkdir(parents=True, exist_ok=True)
        probe = config.data_dir / f".write-test-{uuid.uuid4().hex}"
        probe.write_text("ok", encoding="utf-8")
        probe.unlink()
    except OSError as exc:
        return Check("Data folder", "fail", f"can't write to {config.data_dir} ({exc})")
    return Check("Data folder", "ok", str(config.data_dir))


def check_llm(llm: LLMConfig, http: httpx.Client, label: str = "LLM") -> Check:
    """Ask the OpenAI-compatible /models endpoint and look for the configured model."""
    url = llm.base_url.rstrip("/") + "/models"
    try:
        response = http.get(url)
        response.raise_for_status()
        models = {m.get("id", "") for m in response.json().get("data", [])}
    except (httpx.HTTPError, ValueError, AttributeError) as exc:
        hint = " (run `ollama serve`)" if llm.provider == "ollama" else ""
        return Check(label, "fail", f"not reachable at {llm.base_url}{hint}: {exc}")
    if llm.model in models:
        return Check(label, "ok", f"{llm.model} at {llm.base_url}")
    hint = f" (run `ollama pull {llm.model}`)" if llm.provider == "ollama" else ""
    return Check(label, "fail", f"{llm.model} not found{hint}")


def check_api_key(llm: LLMConfig, environ: Mapping[str, str]) -> Check:
    if environ.get(llm.api_key_env or ""):
        return Check("Fallback key", "ok", f"{llm.api_key_env} is set")
    return Check("Fallback key", "warn", f"{llm.api_key_env} is not set in .env; fallback off")


def check_user_vault(config: RosieConfig) -> Check:
    if config.user_vault_dir is None:
        return Check("Your vault", "warn", "user_vault_dir not set; read_note won't work")
    if not config.user_vault_dir.is_dir():
        return Check("Your vault", "fail", f"{config.user_vault_dir} doesn't exist")
    return Check("Your vault", "ok", f"{config.user_vault_dir} (read only)")


def check_permissions(path=DEFAULT_POLICY_PATH) -> Check:
    policy = PermissionPolicy.load(path)
    if not policy.actions:
        return Check("Permissions", "warn", f"{path} unreadable; Rosie will ask before everything")
    return Check("Permissions", "ok", f"{len(policy.actions)} actions decided")


def _missing_programs(commands: Mapping[str, list[str]]) -> list[str]:
    missing = []
    for name, command in sorted(commands.items()):
        try:
            find_program(command[0])
        except ToolError:
            missing.append(f"{name} -> {command[0]}")
    return missing


def check_apps(config: RosieConfig) -> Check | None:
    if not config.apps:
        return None
    commands = {name: command_list(cmd) for name, cmd in config.apps.items()}
    missing = _missing_programs(commands)
    if missing:
        return Check("Apps", "fail", "not found: " + "; ".join(missing) + " (fix rosie.yaml)")
    return Check("Apps", "ok", ", ".join(sorted(commands)) + " (asks before opening)")


def check_scripts(config: RosieConfig) -> Check | None:
    if not config.scripts:
        return None
    problems = _missing_programs({n: s.command for n, s in config.scripts.items()})
    problems += [
        f"{name}: folder {s.cwd} doesn't exist"
        for name, s in sorted(config.scripts.items())
        if s.cwd is not None and not s.cwd.is_dir()
    ]
    if problems:
        return Check("Scripts", "fail", "; ".join(problems) + " (fix rosie.yaml)")
    return Check("Scripts", "ok", ", ".join(sorted(config.scripts)) + " (asks before running)")


def check_calendar(
    config: RosieConfig, environ: Mapping[str, str], http: httpx.Client | None, online: bool
) -> Check | None:
    """Never prints the iCal address: it's a secret, like an API key."""
    calendar = calendar_of(config, environ)
    if calendar is None:
        return None
    if calendar.file is None and calendar.url is None:
        return Check("Calendar", "warn", calendar.missing)
    if calendar.file is not None and not calendar.file.is_file():
        return Check("Calendar", "fail", f"{calendar.file} doesn't exist")
    source = str(calendar.file) if calendar.file else f"address in {config.calendar.ics_url_env}"
    if not online:
        return Check("Calendar", "ok", f"{source} (read only)")
    calendar.http = http
    try:
        text = calendar.text(use_cache=False)
    except CalendarError as exc:
        return Check("Calendar", "fail", str(exc))
    return Check("Calendar", "ok", f"{source}: {text.count('BEGIN:VEVENT')} events (read only)")


def check_web(http: httpx.Client) -> Check:
    from rosie.web import SEARCH_URL, USER_AGENT

    try:
        response = http.get(SEARCH_URL, headers={"User-Agent": USER_AGENT})
    except httpx.HTTPError as exc:
        return Check("Web search", "warn", f"DuckDuckGo not reachable ({exc.__class__.__name__})")
    if response.status_code >= 400:
        return Check("Web search", "warn", f"DuckDuckGo answered {response.status_code}")
    return Check("Web search", "ok", "DuckDuckGo reachable, no key needed")


def hands_checks(
    config: RosieConfig,
    environ: Mapping[str, str],
    online: bool = False,
    web_http: httpx.Client | None = None,
) -> list[Check]:
    checks = [check_apps(config), check_scripts(config)]
    checks.append(check_calendar(config, environ, web_http, online))
    if online and config.web.enabled:
        checks.append(check_web(web_http or httpx.Client(timeout=config.web.timeout_s)))
    return [c for c in checks if c is not None]


def run_checks(
    config: RosieConfig,
    http: httpx.Client | None = None,
    environ: Mapping[str, str] | None = None,
    online: bool = False,
    web_http: httpx.Client | None = None,
) -> list[Check]:
    """`online` adds the web search and calendar download checks (only `rosie doctor`)."""
    environ = os.environ if environ is None else environ
    http = http or httpx.Client(timeout=5.0)
    checks = [
        check_python(),
        check_data_dir(config),
        check_llm(config.llm, http),
    ]
    if config.fallback_llm is not None:
        if config.fallback_llm.api_key_env:
            checks.append(check_api_key(config.fallback_llm, environ))
        checks.append(Check("Fallback LLM", "ok", f"{config.fallback_llm.model} configured"))
    checks += [check_user_vault(config), check_permissions()]
    return checks + hands_checks(config, environ, online, web_http)


def report(checks: list[Check]) -> tuple[str, int]:
    lines = [c.line() for c in checks]
    failed = sum(c.status == "fail" for c in checks)
    lines.append("All good. Run `rosie chat`." if not failed else f"{failed} check(s) failed.")
    return "\n".join(lines), 1 if failed else 0
