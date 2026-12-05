"""Is there a newer Rosie? One question to GitHub's public releases API.

    rosie update-check

Rosie's releases are built by CI (.github/workflows/release.yml) and published on
GitHub. This compares the running version with the latest release and says what to
do. It only runs when you ask: Rosie never phones home on her own, and the check
needs no account or key (GitHub allows 60 such requests an hour per address).
"""

from __future__ import annotations

import re
from dataclasses import dataclass

import httpx

from rosie import __version__

REPO = "renissshh/rosie"
API = "https://api.github.com/repos/{repo}/releases/latest"
TAG = re.compile(r"^v?(\d+)\.(\d+)(?:\.(\d+))?$")


class UpdateCheckError(RuntimeError):
    """GitHub couldn't be asked, or gave an answer that makes no sense."""


def parse_version(text: str) -> tuple[int, int, int]:
    """'v1.1' -> (1, 1, 0), '1.0.2' -> (1, 0, 2). Tags drop a .0 patch (v1.1 is 1.1.0)."""
    match = TAG.match(text.strip())
    if match is None:
        raise ValueError(f"not a version: {text!r}")
    major, minor, patch = match.groups()
    return int(major), int(minor), int(patch or 0)


@dataclass(frozen=True)
class Release:
    tag: str
    url: str
    installer: str | None  # download link for the orb's Windows installer, if attached


def latest_release(http: httpx.Client, repo: str = REPO) -> Release | None:
    """The newest published release, or None if the repo has none yet."""
    try:
        response = http.get(
            API.format(repo=repo), headers={"Accept": "application/vnd.github+json"}
        )
    except httpx.HTTPError as exc:
        raise UpdateCheckError(f"couldn't reach GitHub ({exc.__class__.__name__})") from exc
    if response.status_code == 404:
        return None
    if response.status_code != 200:
        raise UpdateCheckError(f"GitHub answered {response.status_code}")
    try:
        data = response.json()
        installer = next(
            (
                asset["browser_download_url"]
                for asset in data.get("assets", [])
                if asset["name"].lower().endswith("-setup.exe")
            ),
            None,
        )
        return Release(tag=data["tag_name"], url=data["html_url"], installer=installer)
    except (ValueError, KeyError, TypeError, AttributeError) as exc:
        raise UpdateCheckError("GitHub's answer wasn't a release") from exc


def update_message(current: str, latest: Release | None) -> str:
    """What to tell you, in one or two lines."""
    if latest is None:
        return f"You have Rosie {current}. No releases are published yet."
    try:
        newer = parse_version(latest.tag) > parse_version(current)
    except ValueError:
        return f"You have Rosie {current}; the latest release is {latest.tag}: {latest.url}"
    if not newer:
        return f"You have Rosie {current}, the latest release ({latest.tag})."
    lines = [f"Rosie {latest.tag} is out (you have {current}): {latest.url}"]
    if latest.installer:
        lines.append("To update: `git pull`, then run scripts\\install-windows.ps1 -OrbFromRelease")
    else:
        lines.append("To update: `git pull`, then run scripts\\install-windows.ps1")
    return "\n".join(lines)


def run_update_check(http: httpx.Client | None = None, current: str = __version__) -> int:
    """`rosie update-check`: 0 when it could tell you, 1 when GitHub couldn't be asked."""
    http = http or httpx.Client(timeout=10.0, follow_redirects=True)
    try:
        print(update_message(current, latest_release(http)))
    except UpdateCheckError as exc:
        print(f"Couldn't check for updates: {exc}. Try again later.")
        return 1
    return 0
