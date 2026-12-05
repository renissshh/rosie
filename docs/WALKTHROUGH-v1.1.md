# v1.1 walkthrough: "one download"

![Rosie](brand/wordmark.svg)

v1.0 worked, but trying it meant a developer setup: the orb had to be compiled on the
laptop with Rust and Node.js. Sprint 7 makes every version that reaches `main` a GitHub
Release with files you can download and check, and lets Rosie tell you when there's a
newer one. Builds on [v1.0](WALKTHROUGH-v1.0.md). Everyday use: [USER-GUIDE.md](USER-GUIDE.md).

## What works

```text
merge dev into main             -> CI builds the orb installer on Windows, the wheel on
                                   Linux, writes SHA256SUMS.txt and publishes "Rosie v1.1"
install-windows.ps1 -OrbFromRelease
                                -> downloads the installer to D:\Rosie\downloads\v1.1,
                                   checks its SHA-256, starts it (no Rust, no Node.js)
a tampered download             -> deleted, never run; "run this again to re-download"
rosie update-check              -> "You have Rosie 1.1.0, the latest release (v1.1)."
release.py verify Downloads     -> "all files match SHA256SUMS.txt"
```

## The pieces

```text
.github/workflows/release.yml   plan (released yet?) -> orb (Windows) + package (Linux)
                                -> publish (checksums, tag if needed, release)
scripts/release.py              tag, title, notes, checksums, verify: all unit-tested;
                                the workflow only calls these
src/rosie/update.py             one GET to GitHub's public API, only when you ask
scripts/install-windows.ps1     -OrbFromRelease, -ReleaseFolder, -NoLaunch
ci.yml                          builds the real installer on every dev push, and runs
                                -OrbFromRelease against a good and a tampered fake release
```

Decision: [0005-releases.md](decisions/0005-releases.md).

## Design decisions worth explaining

- **CI builds, the laptop doesn't.** A Windows runner is the real target and is free for a
  public repo. The laptop only downloads one file.
- **Checksums instead of code signing.** A signing certificate costs money every year and
  Rosie stays free. SHA256SUMS.txt, written by the same job that built the files, lets you
  check a download with `release.py verify` or PowerShell's `Get-FileHash`. Windows still
  shows "unknown publisher" once; the docs say so up front.
- **The workflow is thin.** Every decision (which tag, the release name, the notes, the
  checksum format) is a Python function with tests. A test fails if the workflow calls a
  `release.py` command that doesn't exist, and another keeps the PowerShell checksum check
  in the same format as `release.py checksums`.
- **Idempotent on every push.** A version that already has a release is skipped. The tag
  workflow and the release workflow both tag the merge; whichever is first wins and the
  other treats "already exists" as done.
- **Release checks per sprint.** `release.py check` used to want the whole plan done for
  1.0 only. Now a sprint release needs its own sprint and the earlier ones done, so a
  planned Sprint 8 doesn't block v1.1, and v1.1 can't ship with Sprint 7 unfinished.
- **No phoning home.** `rosie update-check` runs only when you type it, with no account
  or key.

## Try it

- Releases page: https://github.com/renissshh/rosie/releases
- On the laptop: `git pull`, then
  `powershell -ExecutionPolicy Bypass -File scripts\install-windows.ps1 -OrbFromRelease`.
- `rosie update-check` any time.
