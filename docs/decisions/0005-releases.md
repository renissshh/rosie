# 0005: Releases are built by CI and published on GitHub

Date: 2026-12-05 · Decided by: renissshh (asked for everything built and pushed to GitHub) · Status: accepted

## Context

Up to v1.0, a release was only a tag. Getting the orb meant installing Rust and Node.js
on the laptop and running `install-windows.ps1 -Orb`, which compiles for several
minutes. Nobody could try Rosie without a full developer setup.

## Decision

- `.github/workflows/release.yml` runs on every push to `main`. If the version in the
  repo has no GitHub Release yet, it builds the orb installer on a Windows runner and the
  Python wheel and source package on Linux, writes `SHA256SUMS.txt`, and publishes them
  as a release named after the CHANGELOG heading, with that section as the notes.
- A version that is already released is skipped, so it is safe on every push.
- The logic (tag name, title, notes, checksums, tagging) is in `scripts/release.py`, with
  unit tests; the workflow only calls it. A test checks the workflow uses only commands
  that exist.
- The release job tags the merge itself if the tag workflow hasn't yet; whichever runs
  first wins, and "tag already exists" counts as done.

## Why

- Building on a Windows runner tests the real target and costs nothing (public repo).
- Checksums let you check a download on Windows with no extra tools (`release.py verify`
  or `Get-FileHash`).
- The installer is not code-signed: a certificate costs money, and Rosie stays free.
  Windows SmartScreen may warn on first run ("More info" -> "Run anyway"); the checksum
  is how you know the file is the one CI built.

## Consequences

- `install-windows.ps1 -OrbFromRelease` can download the orb instead of building it.
- `rosie update-check` can compare the running version with the latest release.
- Releases only come from `main`, so `dev` stays the place for unfinished work.
