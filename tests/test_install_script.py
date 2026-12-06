"""scripts/install-windows.ps1 runs on the Windows CI runner (ci.yml: windows-installer).

These checks run everywhere and keep it in step with the Python side: the flags that
`rosie update-check` tells you to use exist, and the installer reads SHA256SUMS.txt in
the format `release.py checksums` writes.
"""

from __future__ import annotations

import importlib.util
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = (ROOT / "scripts" / "install-windows.ps1").read_text(encoding="utf-8")

_spec = importlib.util.spec_from_file_location("release", ROOT / "scripts" / "release.py")
release = importlib.util.module_from_spec(_spec)
sys.modules["release"] = release
_spec.loader.exec_module(release)


def params() -> set[str]:
    block = re.search(r"^param\((.*?)^\)", SCRIPT, re.M | re.S).group(1)
    return set(re.findall(r"\$(\w+)", block))


def test_every_param_is_documented() -> None:
    documented = set(re.findall(r"^\.PARAMETER (\w+)", SCRIPT, re.M))
    assert params() == documented


def test_the_flags_rosie_suggests_exist() -> None:
    from rosie.update import Release, update_message

    message = update_message("1.0.0", Release("v9.9", "u", "https://x/setup.exe"))
    suggested = set(re.findall(r" -(\w+)", message))
    assert suggested == {"OrbFromRelease"}
    assert suggested <= params()


def test_the_installer_reads_release_py_checksums(tmp_path: Path) -> None:
    (tmp_path / "Rosie_9.9.0_x64-setup.exe").write_bytes(b"installer")
    line = release.write_checksums(tmp_path).read_text(encoding="utf-8").splitlines()[0]
    ps_pattern = re.search(r'\$pattern = "(.*?)" \+', SCRIPT).group(1)
    name = "Rosie_9.9.0_x64-setup.exe"
    assert re.match(ps_pattern + re.escape(name) + "$", line)


def test_downloads_stay_in_the_data_dir() -> None:
    # CLAUDE.md: runtime data lives under DataDir (D:\Rosie by default)
    assert '$folder = Join-Path $DataDir "downloads' in SCRIPT


def test_rosie_runs_through_python_not_the_exe_launcher() -> None:
    # Smart App Control blocks pip's unsigned rosie.exe; python.exe is signed.
    assert "& $rosie" not in SCRIPT
    assert "function Invoke-Rosie { & $venvPython -m rosie @args }" in SCRIPT
    assert "Invoke-Rosie --version" in SCRIPT


def test_a_blocked_orb_installer_is_explained_not_fatal() -> None:
    assert re.search(r"try \{\s*Start-Process -FilePath \$setup", SCRIPT)
    start = SCRIPT.index("Start-Process -FilePath $setup")
    assert "Smart App Control" in SCRIPT[start:]
