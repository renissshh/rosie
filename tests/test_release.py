"""scripts/release.py: one version everywhere, and the checklist before tagging."""

from __future__ import annotations

import importlib.util
import re
import shutil
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
_spec = importlib.util.spec_from_file_location("release", ROOT / "scripts" / "release.py")
release = importlib.util.module_from_spec(_spec)
sys.modules["release"] = release  # dataclasses look their module up here
_spec.loader.exec_module(release)


CURRENT = release.read_versions(ROOT)[0][1]  # the version the repo is at now
NEXT = "9.9.0"  # a version no file has yet


def copy_repo_bits(tmp_path: Path) -> Path:
    """The version files, PLAN and CHANGELOG of this repo, in a temp folder."""
    for rel in {spot.path for spot in release.SPOTS} | {"docs/PLAN.md", "CHANGELOG.md"}:
        target = tmp_path / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(ROOT / rel, target)
    for walkthrough in (ROOT / "docs").glob("WALKTHROUGH-*.md"):  # names only: no links
        (tmp_path / "docs" / walkthrough.name).write_text("# walkthrough\n", encoding="utf-8")
    return tmp_path


# -- guards on the real repo (these run on every commit) ------------------------------


def test_every_file_has_the_same_version() -> None:
    found = release.read_versions(ROOT)
    assert len(found) == len(release.SPOTS)
    assert len({v for _, v in found}) == 1, found


def test_package_version_matches_the_files() -> None:
    import rosie

    assert release.read_versions(ROOT)[0][1] == rosie.__version__


def test_no_broken_links_in_the_docs() -> None:
    assert release.broken_links(ROOT) == []


def test_changelog_has_a_section_for_every_tag_so_far() -> None:
    for version in ["0.1.0", "0.2.0", "0.3.0", "0.4.0", "0.5.0"]:
        assert release.changelog_has(version, ROOT), version


# -- bump -----------------------------------------------------------------------------


def test_bump_writes_every_spot(tmp_path: Path) -> None:
    root = copy_repo_bits(tmp_path)
    changed = release.bump(NEXT, root)
    assert len(changed) == 7  # files; package-lock.json holds two spots
    assert {v for _, v in release.read_versions(root)} == {NEXT}


def test_bump_leaves_other_versions_alone(tmp_path: Path) -> None:
    root = copy_repo_bits(tmp_path)
    lock = root / "ui" / "src-tauri" / "Cargo.lock"
    before = lock.read_text(encoding="utf-8")
    release.bump(NEXT, root)
    after = lock.read_text(encoding="utf-8")
    diff = [(a, b) for a, b in zip(before.splitlines(), after.splitlines(), strict=True) if a != b]
    assert diff == [(f'version = "{CURRENT}"', f'version = "{NEXT}"')]


def test_bump_keeps_windows_line_endings(tmp_path: Path) -> None:
    root = copy_repo_bits(tmp_path)
    path = root / "pyproject.toml"
    path.write_bytes(path.read_bytes().replace(b"\r\n", b"\n").replace(b"\n", b"\r\n"))
    release.bump("1.0.0", root)
    data = path.read_bytes()
    assert b'version = "1.0.0"\r\n' in data
    assert b"\n" not in data.replace(b"\r\n", b"")


def test_bump_refuses_a_bad_version(tmp_path: Path) -> None:
    with pytest.raises(release.ReleaseError):
        release.bump("1.0", copy_repo_bits(tmp_path))


# -- check ----------------------------------------------------------------------------


def test_tag_names() -> None:
    assert release.tag_for("1.0.0") == "v1.0"
    assert release.tag_for("0.5.0") == "v0.5"
    assert release.tag_for("1.0.1") == "v1.0.1"


def test_check_catches_drifted_versions(tmp_path: Path) -> None:
    root = copy_repo_bits(tmp_path)
    init = root / "src" / "rosie" / "__init__.py"
    init.write_text(init.read_text(encoding="utf-8").replace(CURRENT, "0.6.0"), encoding="utf-8")
    problems = release.check(root)
    assert problems[0].startswith("versions disagree")
    assert "src/rosie/__init__.py: version 0.6.0" in problems


def test_check_wants_a_changelog_section(tmp_path: Path) -> None:
    root = copy_repo_bits(tmp_path)
    release.bump("0.9.0", root)
    assert "CHANGELOG.md has no `## v0.9` section" in release.check(root)


def test_v1_needs_the_whole_plan_done(tmp_path: Path) -> None:
    root = copy_repo_bits(tmp_path)
    (root / "docs" / "PLAN.md").write_text("- [x] one\n- [ ] two\n", encoding="utf-8")
    (root / "CHANGELOG.md").write_text("## v1.0 done\n", encoding="utf-8")
    (root / "docs" / "WALKTHROUGH-v1.0.md").write_text("# v1.0\n", encoding="utf-8")
    release.bump("1.0.0", root)
    assert release.check(root) == ["docs/PLAN.md not done: two"]
    (root / "docs" / "PLAN.md").write_text("- [x] one\n- [x] two\n", encoding="utf-8")
    assert release.check(root) == []


PLAN = """# Plan

## Sprint 1: Base -> v0.1 "talks"
- [x] a
- [ ] b

## Sprint 2: More -> v0.2 "remembers"
- [ ] c

## Sprint 10: Later -> v1.10
- [ ] z
"""


def test_plan_items_stop_at_the_releases_sprint(tmp_path: Path) -> None:
    (tmp_path / "docs").mkdir()
    (tmp_path / "docs" / "PLAN.md").write_text(PLAN, encoding="utf-8")
    assert release.unchecked_plan_items(tmp_path, "v0.1") == ["b"]
    assert release.unchecked_plan_items(tmp_path, "v0.2") == ["b", "c"]
    assert release.unchecked_plan_items(tmp_path, "v1.1") == ["b", "c", "z"]  # not named: all
    assert release.unchecked_plan_items(tmp_path) == ["b", "c", "z"]


def test_a_later_sprints_open_items_dont_block_this_release(tmp_path: Path) -> None:
    root = copy_repo_bits(tmp_path)
    plan = "## Sprint 1 -> v0.1\n- [x] a\n\n## Sprint 2 -> v0.2\n- [ ] b\n"
    (root / "docs" / "PLAN.md").write_text(plan, encoding="utf-8")
    (root / "CHANGELOG.md").write_text("## v0.1 done\n", encoding="utf-8")
    (root / "docs" / "WALKTHROUGH-v0.1.md").write_text("# v0.1\n", encoding="utf-8")
    release.bump("0.1.0", root)
    assert release.check(root) == []
    release.bump("0.2.0", root)
    (root / "CHANGELOG.md").write_text("## v0.2 done\n", encoding="utf-8")
    (root / "docs" / "WALKTHROUGH-v0.2.md").write_text("# v0.2\n", encoding="utf-8")
    assert release.check(root) == ["docs/PLAN.md not done: b"]


def test_a_sprint_release_needs_its_walkthrough(tmp_path: Path) -> None:
    root = copy_repo_bits(tmp_path)
    (root / "docs" / "PLAN.md").write_text("- [x] all done\n", encoding="utf-8")
    (root / "CHANGELOG.md").write_text("## v0.9 next\n", encoding="utf-8")
    release.bump("0.9.0", root)
    assert release.check(root) == ["docs/WALKTHROUGH-v0.9.md is missing"]
    walkthrough = root / "docs" / "WALKTHROUGH-v0.9.md"
    walkthrough.write_text("<!-- draft -->\n# v0.9\n", encoding="utf-8")
    assert release.check(root) == [
        "docs/WALKTHROUGH-v0.9.md is still a draft (remove `<!-- draft -->` when it's finished)"
    ]
    walkthrough.write_text("# v0.9\n", encoding="utf-8")
    assert release.check(root) == []


def test_a_patch_release_needs_no_walkthrough(tmp_path: Path) -> None:
    root = copy_repo_bits(tmp_path)
    (root / "CHANGELOG.md").write_text("## v0.5.1 a fix\n", encoding="utf-8")
    release.bump("0.5.1", root)
    assert release.check(root) == []


def test_every_tagged_walkthrough_is_finished() -> None:
    for version in ("0.1.0", "0.2.0", "0.3.0", "0.4.0", "0.5.0"):
        assert release.walkthrough_problems(version) == []


def test_broken_links_finds_missing_files_but_not_web_links_or_code(tmp_path: Path) -> None:
    (tmp_path / "docs").mkdir()
    (tmp_path / "docs" / "real.md").write_text("# real\n", encoding="utf-8")
    (tmp_path / "README.md").write_text(
        "\n".join(
            [
                "[ok](docs/real.md) [anchor](docs/real.md#real) [top](#x)",
                "[web](https://example.com) ![pic](docs/missing.png)",
                "`[not a link](nope.md)`",
                "```",
                "[example](also-nope.md)",
                "```",
                '[gone](docs/gone.md "title")',
            ]
        ),
        encoding="utf-8",
    )
    assert release.broken_links(tmp_path) == [
        "README.md: broken link docs/missing.png",
        "README.md: broken link docs/gone.md",
    ]


def test_main_check_reports_and_exits_1(tmp_path: Path, capsys) -> None:
    root = copy_repo_bits(tmp_path)
    assert release.main(["bump", "0.9.0"], root) == 0
    assert release.main(["check"], root) == 1
    out = capsys.readouterr().out
    assert "Not ready to tag" in out
    assert "no `## v0.9` section" in out


def test_main_check_says_ready(tmp_path: Path, capsys) -> None:
    root = copy_repo_bits(tmp_path)
    tag = release.tag_for(CURRENT)
    (root / "CHANGELOG.md").write_text(f"## {tag} this release\n", encoding="utf-8")
    assert release.main(["check"], root) == 0
    assert f"Ready to tag {tag} ({CURRENT})." in capsys.readouterr().out


# -- tags for sprint merges -----------------------------------------------------------


def test_merge_tags_reads_sprint_merges_oldest_first() -> None:
    log = "\n".join(
        [
            'c3 Merge dev into main: v1.0 "ship"',
            "c2 Merge branch 'x' into dev",
            'c1 Merge dev into main: v0.1 "talks in terminal"',
            "c0 Merge dev into main: v0.1 again (same tag: the first merge keeps it)",
        ]
    )
    assert release.merge_tags(log) == [
        ("v0.1", "c0", "Merge dev into main: v0.1 again (same tag: the first merge keeps it)"),
        ("v1.0", "c3", 'Merge dev into main: v1.0 "ship"'),
    ]


def test_merge_tags_ignores_lookalikes() -> None:
    log = "a1 Merge dev into main: version two\nb2 Merge dev into main: v0.x\n"
    assert release.merge_tags(log) == []


def _git(repo: Path, *args: str) -> str:
    return release.git(repo, "-c", "user.name=t", "-c", "user.email=t@t", *args)


def test_tag_merges_in_a_real_repo(tmp_path: Path) -> None:
    if shutil.which("git") is None:
        pytest.skip("git not installed")
    repo = tmp_path / "repo"
    repo.mkdir()
    _git(repo, "init", "-q", "-b", "main")
    _git(repo, "commit", "-q", "--allow-empty", "-m", "start")
    for version in ["v0.1", "v0.2"]:
        _git(repo, "checkout", "-q", "-b", "dev")
        _git(repo, "commit", "-q", "--allow-empty", "-m", f"work for {version}")
        _git(repo, "checkout", "-q", "main")
        _git(repo, "merge", "-q", "--no-ff", "dev", "-m", f'Merge dev into main: {version} "x"')
        _git(repo, "branch", "-q", "-D", "dev")
    _git(repo, "tag", "-a", "v0.1", "HEAD~1", "-m", "made by hand")

    # tag -a needs an identity; CI sets one in tag.yml, the test sets it for this repo
    _git(repo, "config", "user.name", "t")
    _git(repo, "config", "user.email", "t@t")
    assert release.tag_merges(repo) == ["v0.2"]  # v0.1 already had one
    assert release.tag_merges(repo) == []  # safe to run again
    assert _git(repo, "rev-list", "-n1", "v0.2") == _git(repo, "rev-parse", "HEAD")
    assert "made by hand" in _git(repo, "tag", "-n1", "v0.1")


def _repo_with_two_sprint_merges(tmp_path: Path) -> tuple[Path, Path]:
    if shutil.which("git") is None:
        pytest.skip("git not installed")
    remote, repo = tmp_path / "remote.git", tmp_path / "repo"
    _git(tmp_path, "init", "-q", "--bare", str(remote))
    repo.mkdir()
    _git(repo, "init", "-q", "-b", "main")
    _git(repo, "config", "user.name", "t")
    _git(repo, "config", "user.email", "t@t")
    _git(repo, "commit", "-q", "--allow-empty", "-m", "start")
    for version in ["v0.1", "v0.2"]:
        _git(repo, "checkout", "-q", "-b", "dev")
        _git(repo, "commit", "-q", "--allow-empty", "-m", f"work for {version}")
        _git(repo, "checkout", "-q", "main")
        _git(repo, "merge", "-q", "--no-ff", "dev", "-m", f'Merge dev into main: {version} "x"')
        _git(repo, "branch", "-q", "-D", "dev")
    _git(repo, "remote", "add", "origin", str(remote))
    return repo, remote


def test_push_tags_sends_each_tag(tmp_path: Path) -> None:
    repo, remote = _repo_with_two_sprint_merges(tmp_path)
    created = release.tag_merges(repo)
    assert release.push_tags(repo, created) == {}
    assert _git(remote, "tag", "--list").split() == ["v0.1", "v0.2"]


def test_a_workflow_refusal_is_reported_not_fatal(tmp_path: Path, monkeypatch, capsys) -> None:
    repo, remote = _repo_with_two_sprint_merges(tmp_path)
    real_git = release.git

    def github(root: Path, *args: str) -> str:
        if args[:2] == ("push", "origin") and args[2].endswith("v0.1"):
            raise release.ReleaseError(
                "git push: ! [remote rejected] v0.1 -> v0.1 (refusing to allow a GitHub App "
                "to create or update workflow `.github/workflows/ci.yml` without `workflows` "
                "permission)"
            )
        return real_git(root, *args)

    monkeypatch.setattr(release, "git", github)
    assert release.main(["tag-merges", "--push"], repo) == 0
    out = capsys.readouterr().out
    assert "tagged v0.2" in out
    assert "::warning::v0.1 needs a personal push" in out
    assert _git(remote, "tag", "--list").split() == ["v0.2"]
    assert "v0.1" not in _git(repo, "tag", "--list").split()  # tried again next run


def test_a_github_server_error_on_an_old_tag_does_not_stop_the_rest(
    tmp_path: Path, monkeypatch, capsys
) -> None:
    repo, remote = _repo_with_two_sprint_merges(tmp_path)
    real_git = release.git

    def github(root: Path, *args: str) -> str:
        if args[:2] == ("push", "origin") and args[2].endswith("v0.1"):
            raise release.ReleaseError(
                "git push origin refs/tags/v0.1: remote: Internal Server Error\n"
                " ! [remote rejected] v0.1 -> v0.1 (Internal Server Error)"
            )
        return real_git(root, *args)

    monkeypatch.setattr(release, "git", github)
    assert release.main(["tag-merges", "--push"], repo) == 0
    out = capsys.readouterr().out
    assert "tagged v0.2" in out
    assert "::warning::v0.1 not pushed (GitHub server error); next run retries" in out
    assert _git(remote, "tag", "--list").split() == ["v0.2"]
    assert "v0.1" not in _git(repo, "tag", "--list").split()


def test_other_push_errors_still_fail(tmp_path: Path, monkeypatch) -> None:
    repo, _ = _repo_with_two_sprint_merges(tmp_path)
    real_git = release.git

    def offline(root: Path, *args: str) -> str:
        if args[0] == "push":
            raise release.ReleaseError("git push: could not resolve host")
        return real_git(root, *args)

    monkeypatch.setattr(release, "git", offline)
    with pytest.raises(release.ReleaseError, match="could not resolve host"):
        release.push_tags(repo, release.tag_merges(repo))


# -- release notes --------------------------------------------------------------------

CHANGELOG = """# Changelog

Intro text.

## v1.1 "one download" (2026-12-05)

- Orb installer on every release ([USER-GUIDE.md](docs/USER-GUIDE.md)).
- See [the web](https://example.com) and [a heading](#v10).
- ![shot](docs/images/x.png)

## v1.0 "chief of staff" (2026-11-29)

- Older stuff.
"""


def write_changelog(tmp_path: Path, text: str = CHANGELOG) -> Path:
    (tmp_path / "CHANGELOG.md").write_text(text, encoding="utf-8")
    return tmp_path


def test_changelog_section_is_only_that_release(tmp_path: Path) -> None:
    section = release.changelog_section("1.1.0", write_changelog(tmp_path))
    assert section.startswith("- Orb installer")
    assert "Older stuff" not in section
    assert "one download" not in section  # the heading is the release title, not the body
    assert release.changelog_section("1.0.0", tmp_path) == "- Older stuff."


def test_changelog_section_with_windows_line_endings(tmp_path: Path) -> None:
    write_changelog(tmp_path, CHANGELOG.replace("\n", "\r\n"))
    assert "Older stuff" not in release.changelog_section("1.1.0", tmp_path)


def test_changelog_section_missing(tmp_path: Path) -> None:
    with pytest.raises(release.ReleaseError, match="v2.0"):
        release.changelog_section("2.0.0", write_changelog(tmp_path))


def test_release_notes_pin_relative_links_to_the_tag(tmp_path: Path) -> None:
    notes = release.release_notes("1.1.0", write_changelog(tmp_path), repo="me/rosie")
    assert "(https://github.com/me/rosie/blob/v1.1/docs/USER-GUIDE.md)" in notes
    assert "![shot](https://github.com/me/rosie/blob/v1.1/docs/images/x.png)" in notes
    assert "[the web](https://example.com)" in notes  # web links untouched
    assert "[a heading](#v10)" in notes  # anchors untouched
    assert "SHA256SUMS.txt" in notes


def test_release_notes_for_the_real_changelog() -> None:
    notes = release.release_notes(CURRENT)
    assert "](docs/" not in notes  # every relative link was made absolute


def test_main_tag_and_notes(tmp_path: Path, capsys) -> None:
    root = copy_repo_bits(tmp_path)
    assert release.main(["tag"], root) == 0
    assert capsys.readouterr().out.strip() == release.tag_for(CURRENT)
    assert release.main(["notes"], root) == 0
    assert "SHA256SUMS.txt" in capsys.readouterr().out


# -- checksums ------------------------------------------------------------------------


def release_folder(tmp_path: Path) -> Path:
    folder = tmp_path / "dist"
    folder.mkdir()
    (folder / "Rosie_1.1.0_x64-setup.exe").write_bytes(b"MZ fake installer")
    (folder / "rosie-1.1.0-py3-none-any.whl").write_bytes(b"PK fake wheel")
    (folder / "sub").mkdir()  # folders are not release files
    return folder


def test_checksums_match_sha256sum_format(tmp_path: Path) -> None:
    import hashlib

    folder = release_folder(tmp_path)
    sums = release.write_checksums(folder)
    lines = sums.read_bytes().decode().splitlines()
    assert [line.split("  ")[1] for line in lines] == [
        "Rosie_1.1.0_x64-setup.exe",
        "rosie-1.1.0-py3-none-any.whl",
    ]
    assert lines[0].split("  ")[0] == hashlib.sha256(b"MZ fake installer").hexdigest()
    assert b"\r\n" not in sums.read_bytes()


def test_checksums_order_is_the_same_on_every_os(tmp_path: Path, monkeypatch) -> None:
    folder = release_folder(tmp_path)
    real_iterdir = Path.iterdir
    # Windows lists and compares names ignoring case; force the "other" order
    monkeypatch.setattr(Path, "iterdir", lambda self: reversed(list(real_iterdir(self))))
    names = [
        line.split("  ")[1] for line in release.write_checksums(folder).read_text().splitlines()
    ]
    assert names == sorted(names)  # "R" < "r": byte order, not case-folded


def test_checksums_rewrite_skips_their_own_file(tmp_path: Path) -> None:
    folder = release_folder(tmp_path)
    release.write_checksums(folder)
    assert "SHA256SUMS" not in release.write_checksums(folder).read_text()


def test_checksums_of_an_empty_folder(tmp_path: Path) -> None:
    with pytest.raises(release.ReleaseError, match="no files"):
        release.write_checksums(tmp_path)


def test_verify_passes_then_catches_a_changed_file(tmp_path: Path) -> None:
    folder = release_folder(tmp_path)
    release.write_checksums(folder)
    assert release.verify_checksums(folder) == []
    (folder / "rosie-1.1.0-py3-none-any.whl").write_bytes(b"tampered")
    assert release.verify_checksums(folder) == [
        "rosie-1.1.0-py3-none-any.whl: checksum does not match (download it again)"
    ]


def test_verify_accepts_a_partial_download(tmp_path: Path) -> None:
    folder = release_folder(tmp_path)
    release.write_checksums(folder)
    (folder / "rosie-1.1.0-py3-none-any.whl").unlink()  # only the installer downloaded
    assert release.verify_checksums(folder) == []
    (folder / "Rosie_1.1.0_x64-setup.exe").unlink()
    assert release.verify_checksums(folder) == [
        "none of the files in SHA256SUMS.txt are in " + str(folder)
    ]


def test_verify_refuses_paths_and_junk(tmp_path: Path) -> None:
    folder = release_folder(tmp_path)
    (folder / "SHA256SUMS.txt").write_text(f"{'0' * 64}  ../evil.exe\nnot a line\n")
    problems = release.verify_checksums(folder)
    assert len(problems) == 2 and all("bad line" in p for p in problems)
    assert release.verify_checksums(tmp_path) == [f"SHA256SUMS.txt not found in {tmp_path}"]


def test_main_checksums_and_verify(tmp_path: Path, capsys) -> None:
    folder = release_folder(tmp_path)
    assert release.main(["checksums", str(folder)]) == 0
    assert release.main(["verify", str(folder)]) == 0
    assert "all files match" in capsys.readouterr().out
    (folder / "Rosie_1.1.0_x64-setup.exe").write_bytes(b"x")
    assert release.main(["verify", str(folder)]) == 1


def test_a_tag_origin_already_has_counts_as_pushed(tmp_path: Path) -> None:
    repo, remote = _repo_with_two_sprint_merges(tmp_path)
    created = release.tag_merges(repo)
    # the other workflow got there first, with its own tag object for v0.1
    _git(repo, "push", "origin", "refs/tags/v0.1")
    _git(remote, "tag", "-d", "v0.1")
    _git(remote, "tag", "v0.1", _git(repo, "rev-list", "-n1", "v0.1").strip())
    assert release.push_tags(repo, created) == {}
    assert _git(remote, "tag", "--list").split() == ["v0.1", "v0.2"]


def test_release_title_drops_the_date(tmp_path: Path) -> None:
    write_changelog(tmp_path)
    assert release.release_title("1.1.0", tmp_path) == 'v1.1 "one download"'
    assert release.release_title("1.0.0", tmp_path) == 'v1.0 "chief of staff"'
    (tmp_path / "CHANGELOG.md").write_text("## v2.0\n", encoding="utf-8")
    assert release.release_title("2.0.0", tmp_path) == "v2.0"
    with pytest.raises(release.ReleaseError):
        release.release_title("3.0.0", tmp_path)


# -- the release workflow -------------------------------------------------------------


def release_workflow() -> dict:
    import yaml

    return yaml.safe_load((ROOT / ".github" / "workflows" / "release.yml").read_text())


def test_release_workflow_runs_on_main_and_can_write() -> None:
    wf = release_workflow()
    on = wf[True]  # YAML 1.1 reads the key `on` as True
    assert on["push"]["branches"] == ["main"]
    assert "workflow_dispatch" in on
    assert wf["permissions"] == {"contents": "write"}


def test_release_workflow_builds_the_orb_on_windows() -> None:
    jobs = release_workflow()["jobs"]
    assert jobs["orb"]["runs-on"] == "windows-latest"
    steps = " ".join(str(step.get("run", "")) for step in jobs["orb"]["steps"])
    assert "npm run tauri build" in steps
    assert jobs["publish"]["needs"] == ["plan", "orb", "package"]
    for job in ("orb", "package"):
        assert jobs[job]["if"] == "needs.plan.outputs.publish == 'true'"


def test_release_workflow_uses_the_tested_commands() -> None:
    runs = " ".join(
        str(step.get("run", ""))
        for job in release_workflow()["jobs"].values()
        for step in job["steps"]
    )
    commands = set(re.findall(r"scripts/release\.py ([a-z-]+)", runs))
    assert commands == {"tag", "check", "checksums", "verify", "tag-merges", "notes", "title"}
    for command in commands:  # every one is a real subcommand (exits 0 on --help)
        with pytest.raises(SystemExit) as exit_:
            release.main([command, "--help"])
        assert exit_.value.code == 0
