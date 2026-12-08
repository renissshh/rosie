"""Release helper: one version everywhere, and a checklist before tagging.

    python scripts/release.py versions        # where the version lives, and what it is
    python scripts/release.py bump 1.0.0      # write a new version into all of them
    python scripts/release.py check           # is this commit ready to tag?
    python scripts/release.py tag-merges      # tag sprint merges on main that have no tag
    python scripts/release.py tag             # the tag name for the current version (v1.1)
    python scripts/release.py title           # the release's name: v1.1 "one download"
    python scripts/release.py notes           # GitHub release notes from CHANGELOG.md
    python scripts/release.py checksums DIR   # write DIR/SHA256SUMS.txt for the release files
    python scripts/release.py verify DIR      # check the files in DIR against it

Rosie's version is written in seven files (Python package, orb page, Tauri shell and
their lock files). `bump` changes all of them at once so they can't drift apart;
`check` refuses a release when:

- the files disagree on the version;
- CHANGELOG.md has no section for it;
- a relative link in a markdown file points at a file that doesn't exist;
- docs/PLAN.md has unchecked items in this release's sprint or an earlier one
  (sprint releases only: v1.1 needs Sprint 1 to 7 done, not Sprint 8).

`tag-merges` is what CI runs on every push to main (.github/workflows/tag.yml): each
sprint merge commit, "Merge dev into main: v0.N ...", gets its tag `v0.N` if it has
none yet, so tags never depend on someone pushing them by hand.

Standard library only, so it runs before anything is installed. Dev tooling:
nothing in Rosie imports it.
"""

from __future__ import annotations

import argparse
import hashlib
import re
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SEMVER = re.compile(r"^\d+\.\d+\.\d+$")


@dataclass(frozen=True)
class VersionSpot:
    """One place the version is written: a file and a regex whose group 1 is the version."""

    path: str
    pattern: str

    def regex(self) -> re.Pattern[str]:
        return re.compile(self.pattern, re.MULTILINE)


SPOTS = [
    VersionSpot("pyproject.toml", r'^version = "([^"]+)"'),
    VersionSpot("src/rosie/__init__.py", r'^__version__ = "([^"]+)"'),
    VersionSpot("ui/package.json", r'^  "version": "([^"]+)"'),
    # package-lock.json has the version twice: the top level and the root package "".
    VersionSpot("ui/package-lock.json", r'^  "name": "rosie-ui",\n  "version": "([^"]+)"'),
    VersionSpot(
        "ui/package-lock.json",
        r'^    "": \{\n      "name": "rosie-ui",\n      "version": "([^"]+)"',
    ),
    VersionSpot("ui/src-tauri/tauri.conf.json", r'^  "version": "([^"]+)"'),
    VersionSpot("ui/src-tauri/Cargo.toml", r'^version = "([^"]+)"'),
    VersionSpot("ui/src-tauri/Cargo.lock", r'^name = "rosie-ui"\nversion = "([^"]+)"'),
]


class ReleaseError(RuntimeError):
    pass


def read_versions(root: Path = ROOT) -> list[tuple[VersionSpot, str]]:
    found = []
    for spot in SPOTS:
        text = (root / spot.path).read_text(encoding="utf-8")
        match = spot.regex().search(text)
        if match is None:
            raise ReleaseError(f"{spot.path}: version not found (pattern {spot.pattern!r})")
        found.append((spot, match.group(1)))
    return found


def bump(new: str, root: Path = ROOT) -> list[str]:
    """Write `new` into every spot. Returns the files changed."""
    if not SEMVER.match(new):
        raise ReleaseError(f"{new!r} is not a version like 1.0.0")
    changed: list[str] = []
    for spot in SPOTS:
        path = root / spot.path
        # bytes in, bytes out: keeps the file's own line endings (CRLF on a Windows checkout)
        text = path.read_bytes().decode("utf-8")
        flat = text.replace("\r\n", "\n")
        match = spot.regex().search(flat)
        if match is None:
            raise ReleaseError(f"{spot.path}: version not found")
        flat = flat[: match.start(1)] + new + flat[match.end(1) :]
        if "\r\n" in text:
            flat = flat.replace("\n", "\r\n")
        if flat != text:
            path.write_bytes(flat.encode("utf-8"))
            if spot.path not in changed:
                changed.append(spot.path)
    return changed


# -- checks ---------------------------------------------------------------------------

LINK = re.compile(r"!?\[[^\]]*\]\(([^)\s]+)(?:\s+\"[^\"]*\")?\)")
SKIP_DIRS = {"node_modules", ".git", "dist", "target", ".venv", ".pytest_cache"}


def markdown_files(root: Path = ROOT) -> list[Path]:
    return sorted(
        p for p in root.rglob("*.md") if not SKIP_DIRS.intersection(p.relative_to(root).parts[:-1])
    )


def broken_links(root: Path = ROOT) -> list[str]:
    """Relative links and images in markdown that point at missing files.

    Web links (http, mailto) and same-page anchors (#...) are not checked; links
    inside code blocks are ignored, since they are examples, not links.
    """
    problems = []
    for md in markdown_files(root):
        text = re.sub(r"```.*?```", "", md.read_text(encoding="utf-8"), flags=re.DOTALL)
        text = re.sub(r"`[^`\n]*`", "", text)
        for target in LINK.findall(text):
            if re.match(r"^[a-z][a-z0-9+.-]*:", target, re.IGNORECASE) or target.startswith("#"):
                continue
            path = target.split("#", 1)[0]
            if path and not (md.parent / path).exists():
                problems.append(f"{md.relative_to(root).as_posix()}: broken link {target}")
    return problems


def changelog_has(version: str, root: Path = ROOT) -> bool:
    """CHANGELOG.md sections are headed `## v1.0 ...` or `## v0.5 ...` (the tag name)."""
    path = root / "CHANGELOG.md"
    if not path.is_file():
        return False
    tag = tag_for(version)
    return re.search(rf"^## {re.escape(tag)}\b", path.read_text(encoding="utf-8"), re.M) is not None


def tag_for(version: str) -> str:
    """1.0.0 -> v1.0, 0.5.0 -> v0.5, 1.0.1 -> v1.0.1 (the repo's tag names)."""
    major, minor, patch = version.split(".")
    return f"v{major}.{minor}" + (f".{patch}" if patch != "0" else "")


DRAFT_MARK = "<!-- draft -->"


def walkthrough_problems(version: str, root: Path = ROOT) -> list[str]:
    """Every sprint release (patch 0) has a finished docs/WALKTHROUGH-vX.Y.md.

    A walkthrough written ahead of its release starts with `<!-- draft -->`; the
    mark comes out when the release is ready, so a half-written one can't be tagged.
    Patch releases (v1.0.1) are fixes and need no walkthrough of their own.
    """
    if not version.endswith(".0"):
        return []
    rel = f"docs/WALKTHROUGH-{tag_for(version)}.md"
    path = root / rel
    if not path.is_file():
        return [f"{rel} is missing"]
    if DRAFT_MARK in path.read_text(encoding="utf-8"):
        return [f"{rel} is still a draft (remove `{DRAFT_MARK}` when it's finished)"]
    return []


def unchecked_plan_items(root: Path = ROOT, tag: str | None = None) -> list[str]:
    """Unchecked `- [ ]` items in docs/PLAN.md, up to the end of `tag`'s sprint.

    Sprint headings end with the release they lead to (`## Sprint 6: ... -> v1.0`),
    so items in later sprints, planned but not started, don't hold this release
    back. With no tag, or no heading naming it, every item counts.
    """
    lines = (root / "docs" / "PLAN.md").read_text(encoding="utf-8").splitlines()
    if tag is not None:
        heading = re.compile(rf"^## .*-> {re.escape(tag)}(\s|$)")
        start = next((i for i, line in enumerate(lines) if heading.match(line)), None)
        if start is not None:
            end = next(
                (i for i in range(start + 1, len(lines)) if lines[i].startswith("## ")),
                len(lines),
            )
            lines = lines[:end]
    return [line[len("- [ ] ") :] for line in lines if line.startswith("- [ ] ")]


def check(root: Path = ROOT) -> list[str]:
    """Everything that stops this commit from being tagged. Empty = ready."""
    problems: list[str] = []
    found = read_versions(root)
    distinct = {v for _, v in found}
    if len(distinct) > 1:
        problems += [f"{spot.path}: version {v}" for spot, v in found]
        problems.insert(0, "versions disagree (fix with `python scripts/release.py bump X.Y.Z`):")
        return problems
    version = distinct.pop()
    if not changelog_has(version, root):
        problems.append(f"CHANGELOG.md has no `## {tag_for(version)}` section")
    problems += walkthrough_problems(version, root)
    problems += broken_links(root)
    if version.endswith(".0"):  # sprint releases; patch releases are fixes in between
        unchecked = unchecked_plan_items(root, tag_for(version))
        problems += [f"docs/PLAN.md not done: {item}" for item in unchecked]
    return problems


# -- release notes --------------------------------------------------------------------

REPO = "renissshh/rosie"


def changelog_section(version: str, root: Path = ROOT) -> str:
    """The body of CHANGELOG.md's `## vX.Y ...` section for `version`, without its heading."""
    text = (root / "CHANGELOG.md").read_text(encoding="utf-8").replace("\r\n", "\n")
    tag = tag_for(version)
    match = re.search(rf"^## {re.escape(tag)}\b[^\n]*\n(.*?)(?=^## |\Z)", text, re.M | re.S)
    if match is None:
        raise ReleaseError(f"CHANGELOG.md has no `## {tag}` section")
    return match.group(1).strip()


def release_title(version: str, root: Path = ROOT) -> str:
    """The release's name from its CHANGELOG heading: `v1.0 "chief of staff"` (no date)."""
    text = (root / "CHANGELOG.md").read_text(encoding="utf-8").replace("\r\n", "\n")
    tag = tag_for(version)
    match = re.search(
        rf"^## ({re.escape(tag)}\b[^\n]*?)(?:\s*\(\d{{4}}-\d\d-\d\d\))?\s*$", text, re.M
    )
    if match is None:
        raise ReleaseError(f"CHANGELOG.md has no `## {tag}` section")
    return match.group(1).strip()


def release_notes(version: str, root: Path = ROOT, repo: str = REPO) -> str:
    """Release notes for GitHub: the CHANGELOG section, with its relative links made absolute.

    A link like `(docs/COACHES.md)` works inside the repo but not on a release page,
    so it becomes a link to that file *at the release's tag*: the notes keep pointing
    at the docs as they were when the release was made.
    """
    tag = tag_for(version)
    body = changelog_section(version, root)

    def absolute(match: re.Match[str]) -> str:
        target = match.group(2)
        if re.match(r"^[a-z][a-z0-9+.-]*:", target, re.IGNORECASE) or target.startswith("#"):
            return match.group(0)
        return f"{match.group(1)}(https://github.com/{repo}/blob/{tag}/{target})"

    body = re.sub(r"(!?\[[^\]]*\])\(([^)\s]+)\)", absolute, body)
    install = (
        "### Install on Windows\n\n"
        "Download `SHA256SUMS.txt` and the files you want, check them (see the user guide), then "
        f"follow [docs/USER-GUIDE.md](https://github.com/{repo}/blob/{tag}/docs/USER-GUIDE.md)."
    )
    return f"{body}\n\n{install}\n"


# -- checksums ------------------------------------------------------------------------

SUMS = "SHA256SUMS.txt"


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


def write_checksums(folder: Path) -> Path:
    """SHA256SUMS.txt for every file in `folder` (not sub-folders), sorted by name.

    Same format as `sha256sum` ("<hash>  <name>"), so it can be checked on Linux
    with `sha256sum -c` and on Windows with `verify` or PowerShell's Get-FileHash.
    """
    # sort by the exact name: Windows paths compare case-insensitively, and the file
    # must come out the same on every OS
    files = sorted(
        (p for p in folder.iterdir() if p.is_file() and p.name != SUMS), key=lambda p: p.name
    )
    if not files:
        raise ReleaseError(f"{folder}: no files to checksum")
    out = folder / SUMS
    lines = [f"{sha256(p)}  {p.name}\n" for p in files]
    out.write_bytes("".join(lines).encode("utf-8"))  # LF on every OS, like sha256sum
    return out


def verify_checksums(folder: Path) -> list[str]:
    """Problems with the files in `folder` against its SHA256SUMS.txt. Empty = all good.

    Only files that are present are checked (you may download just the installer),
    but at least one must be, and a name in the list may not leave the folder.
    """
    sums = folder / SUMS
    if not sums.is_file():
        return [f"{SUMS} not found in {folder}"]
    problems, checked = [], 0
    for line in sums.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        digest, sep, name = line.partition("  ")
        if not sep or not re.fullmatch(r"[0-9a-f]{64}", digest) or Path(name).name != name:
            problems.append(f"{SUMS}: bad line {line!r}")
            continue
        path = folder / name
        if not path.is_file():
            continue
        checked += 1
        if sha256(path) != digest:
            problems.append(f"{name}: checksum does not match (download it again)")
    if checked == 0 and not problems:
        problems.append(f"none of the files in {SUMS} are in {folder}")
    return problems


# -- tags for sprint merges -----------------------------------------------------------

MERGE_SUBJECT = re.compile(r"^Merge dev into main: (v\d+\.\d+(?:\.\d+)?)\b")


def merge_tags(log: str) -> list[tuple[str, str, str]]:
    """(tag, commit, subject) for each sprint merge in `git log --format='%H %s'` output,
    oldest first. If two merges name the same tag, the first one keeps it."""
    found: dict[str, tuple[str, str, str]] = {}
    for line in reversed(log.strip().splitlines()):
        commit, _, subject = line.partition(" ")
        match = MERGE_SUBJECT.match(subject)
        if match and match.group(1) not in found:
            found[match.group(1)] = (match.group(1), commit, subject)
    return list(found.values())


def git(root: Path, *args: str) -> str:
    result = subprocess.run(
        ["git", *args], cwd=root, capture_output=True, text=True, encoding="utf-8"
    )
    if result.returncode != 0:
        raise ReleaseError(f"git {' '.join(args)}: {result.stderr.strip()}")
    return result.stdout


def tag_merges(root: Path = ROOT, ref: str = "HEAD") -> list[str]:
    """Create the missing sprint-merge tags (annotated, message = the merge subject).
    Returns the tags created; `push_tags` sends them to origin."""
    existing = set(git(root, "tag", "--list").split())
    created = []
    for tag, commit, subject in merge_tags(git(root, "log", "--merges", "--format=%H %s", ref)):
        if tag in existing:
            continue
        git(root, "tag", "-a", tag, commit, "-m", subject)
        created.append(tag)
    return created


WORKFLOW_REFUSAL = "without `workflows` permission"
ALREADY_THERE = "already exists"
# GitHub's own failures. Seen on the v1.2 merge: pushing the old v0.2 tag got
# "remote rejected ... (Internal Server Error)" and stopped the v1.2 release.
SERVER_ERRORS = ("Internal Server Error", "Bad Gateway", "Service Unavailable", "HTTP 5")

NEEDS_PERSONAL_PUSH = "workflows"
TRY_AGAIN = "server error"


def push_tags(root: Path, tags: list[str]) -> dict[str, str]:
    """Push each tag on its own. Returns {tag: why} for the tags that didn't go through.

    CI's own token may not push a tag on a commit whose workflow files differ from
    today's (GitHub's rule, found on the v1.0 merge: v1.0 went through, the older
    v0.1 to v0.5 were refused). Those can only be pushed with a personal login, so
    they are reported (NEEDS_PERSONAL_PUSH) rather than failing every later run.
    A GitHub server error on one tag (TRY_AGAIN) is reported too, so an old tag can't
    block today's release; the release itself still checks its own tag exists
    (`gh release create --verify-tag`). Any other error still fails.
    A tag that origin already has (the release workflow and the tag workflow both
    run on a merge, and either may get there first) counts as pushed.
    """
    failed: dict[str, str] = {}
    for tag in tags:
        try:
            git(root, "push", "origin", f"refs/tags/{tag}")
        except ReleaseError as exc:
            if ALREADY_THERE in str(exc):
                continue
            if WORKFLOW_REFUSAL in str(exc):
                failed[tag] = NEEDS_PERSONAL_PUSH
            elif any(sign in str(exc) for sign in SERVER_ERRORS):
                failed[tag] = TRY_AGAIN
            else:
                raise
            git(root, "tag", "-d", tag)  # so the next run tries it again
    return failed


def main(argv: list[str] | None = None, root: Path = ROOT) -> int:
    parser = argparse.ArgumentParser(prog="release.py", description=__doc__.splitlines()[0])
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("versions", help="show the version in every file")
    bump_cmd = sub.add_parser("bump", help="write a new version into every file")
    bump_cmd.add_argument("version")
    sub.add_parser("check", help="is this commit ready to tag?")
    tags_cmd = sub.add_parser("tag-merges", help="tag sprint merges that have no tag yet")
    tags_cmd.add_argument("--ref", default="HEAD", help="branch to look at (default HEAD)")
    tags_cmd.add_argument("--push", action="store_true", help="also push the new tags")
    sub.add_parser("tag", help="print the tag name for the current version")
    sub.add_parser("title", help="print the release's name from its CHANGELOG heading")
    notes_cmd = sub.add_parser("notes", help="print GitHub release notes for this version")
    notes_cmd.add_argument("--repo", default=REPO, help=f"owner/name (default {REPO})")
    sums_cmd = sub.add_parser("checksums", help=f"write {SUMS} for the files in a folder")
    sums_cmd.add_argument("folder", type=Path)
    verify_cmd = sub.add_parser("verify", help=f"check downloaded files against {SUMS}")
    verify_cmd.add_argument("folder", type=Path)
    args = parser.parse_args(argv)
    try:
        if args.command == "versions":
            for spot, version in read_versions(root):
                print(f"{version:10} {spot.path}")
            return 0
        if args.command == "bump":
            for path in bump(args.version, root):
                print(f"updated {path}")
            return 0
        if args.command == "tag":
            print(tag_for(read_versions(root)[0][1]))
            return 0
        if args.command == "title":
            print(release_title(read_versions(root)[0][1], root))
            return 0
        if args.command == "notes":
            print(release_notes(read_versions(root)[0][1], root, args.repo), end="")
            return 0
        if args.command == "checksums":
            print(f"wrote {write_checksums(args.folder)}")
            return 0
        if args.command == "verify":
            bad = verify_checksums(args.folder)
            print("\n".join(bad) if bad else "all files match " + SUMS)
            return 1 if bad else 0
        if args.command == "tag-merges":
            created = tag_merges(root, args.ref)
            failed = push_tags(root, created) if args.push else {}
            pushed = [t for t in created if t not in failed]
            print("tagged " + ", ".join(pushed) if pushed else "no new tags pushed")
            for tag, why in failed.items():
                # ::warning:: shows up on the run's summary page in GitHub Actions
                if why == NEEDS_PERSONAL_PUSH:
                    print(
                        f"::warning::{tag} needs a personal push (GitHub's CI token may not "
                        "tag commits with older workflow files): run "
                        "`python scripts/release.py tag-merges --push` on your laptop"
                    )
                else:
                    print(f"::warning::{tag} not pushed (GitHub server error); next run retries")
            return 0
        problems = check(root)
    except ReleaseError as exc:
        print(exc)
        return 1
    if problems:
        print("Not ready to tag:")
        print("\n".join(f"  - {p}" for p in problems))
        return 1
    version = read_versions(root)[0][1]
    print(f"Ready to tag {tag_for(version)} ({version}).")
    return 0


if __name__ == "__main__":
    sys.exit(main())
