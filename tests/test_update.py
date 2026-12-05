"""rosie update-check: compares the running version with GitHub's latest release."""

from __future__ import annotations

import httpx
import pytest

from rosie import __version__
from rosie.__main__ import main
from rosie.update import (
    Release,
    UpdateCheckError,
    latest_release,
    parse_version,
    run_update_check,
    update_message,
)

RELEASE_JSON = {
    "tag_name": "v1.2",
    "html_url": "https://github.com/renissshh/rosie/releases/tag/v1.2",
    "assets": [
        {"name": "SHA256SUMS.txt", "browser_download_url": "https://x/SHA256SUMS.txt"},
        {"name": "Rosie_1.2.0_x64-setup.exe", "browser_download_url": "https://x/setup.exe"},
    ],
}


def client(status: int = 200, body: object = RELEASE_JSON, seen: list | None = None):
    def handler(request: httpx.Request) -> httpx.Response:
        if seen is not None:
            seen.append(request)
        return httpx.Response(status, json=body)

    return httpx.Client(transport=httpx.MockTransport(handler))


def test_parse_version() -> None:
    assert parse_version("v1.1") == (1, 1, 0)
    assert parse_version("1.0.2") == (1, 0, 2)
    assert parse_version("v1.10") > parse_version("v1.9")  # numbers, not text
    with pytest.raises(ValueError):
        parse_version("latest")


def test_latest_release_reads_tag_page_and_installer() -> None:
    seen: list[httpx.Request] = []
    release = latest_release(client(seen=seen))
    assert release == Release(
        tag="v1.2",
        url="https://github.com/renissshh/rosie/releases/tag/v1.2",
        installer="https://x/setup.exe",
    )
    assert str(seen[0].url) == "https://api.github.com/repos/renissshh/rosie/releases/latest"
    assert "authorization" not in seen[0].headers  # no account, no key


def test_no_releases_yet_is_not_an_error() -> None:
    assert latest_release(client(404, {"message": "Not Found"})) is None


@pytest.mark.parametrize(
    "http",
    [
        client(403, {"message": "rate limit"}),
        client(200, {"unexpected": True}),
        client(200, ["not", "a", "release"]),
    ],
)
def test_bad_answers_raise(http: httpx.Client) -> None:
    with pytest.raises(UpdateCheckError):
        latest_release(http)


def test_offline_raises_a_readable_error() -> None:
    def down(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("no network", request=request)

    with pytest.raises(UpdateCheckError, match="couldn't reach GitHub"):
        latest_release(httpx.Client(transport=httpx.MockTransport(down)))


def test_messages() -> None:
    newer = Release("v1.2", "https://r/v1.2", "https://x/setup.exe")
    assert update_message("1.1.0", newer).splitlines() == [
        "Rosie v1.2 is out (you have 1.1.0): https://r/v1.2",
        "To update: `git pull`, then run scripts\\install-windows.ps1 -OrbFromRelease",
    ]
    assert "-OrbFromRelease" not in update_message("1.1.0", Release("v1.2", "u", None))
    assert update_message("1.2.0", newer) == "You have Rosie 1.2.0, the latest release (v1.2)."
    assert "latest release" in update_message("1.3.0", newer)  # a dev build ahead of it
    assert "No releases" in update_message("1.1.0", None)
    assert "nightly" in update_message("1.1.0", Release("nightly", "u", None))


def test_run_update_check(capsys) -> None:
    assert run_update_check(client(), current="1.1.0") == 0
    assert "v1.2 is out" in capsys.readouterr().out
    assert run_update_check(client(500, {}), current="1.1.0") == 1
    assert "Couldn't check for updates" in capsys.readouterr().out


def test_cli_command_exists(monkeypatch, capsys) -> None:
    import rosie.update

    monkeypatch.setattr(rosie.update, "run_update_check", lambda: print("checked") or 0)
    assert main(["update-check"]) == 0
    assert capsys.readouterr().out == "checked\n"
    assert __version__
