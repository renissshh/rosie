# Changelog

One section per release tag. `python scripts/release.py check` refuses to tag a
version that has no section here. Details for each release are in its walkthrough.

## v1.2.1 (2026-12-09)

Fixes from a fresh review of the Sprint 1 to 6 code ([PLAN.md](docs/PLAN.md), "Hardening 1").
- Reminders: two Rosie processes (orb + Telegram) no longer fire every job twice; a
  reminder is never lost when the notification fails; "21:30, weekdays" set on a
  Saturday starts on Monday.
- Safety: a link the model builds itself needs your yes (`web.new_link`), so a web page's
  hidden instructions can't send your notes out ([HANDS.md](docs/HANDS.md)). Odd values in
  `permissions.yaml` fail closed instead of crashing.
- Secrets are masked in error tracebacks and in `tool_calls.jsonl`; Groq, Hugging Face and
  GitHub keys are recognised.
- Vault: Windows-special names (`a:b`, `CON`, trailing dots) are refused; the guard that
  keeps rosie-vault apart from your own vault follows symlinks and junctions; per-note
  locks so concurrent writes never lose a line.
- Tasks: an impossible date typed in Obsidian no longer breaks every task feature;
  completing ticks exactly one line; emoji in a title can't fake a due date.
- Nightly review keeps "2.5 km" and "1,500" in one task.

## v1.2 "hands" (2026-12-08)

- `web_search`: DuckDuckGo's plain-HTML results, no key, 10 a minute ([HANDS.md](docs/HANDS.md)).
- `read_webpage`: one public page as plain text. Private and local addresses refused,
  every redirect checked, and the connection pinned to the checked address.
- `open_app` and `run_script`: only what you list in rosie.yaml, no shell, always asks;
  scripts have a time limit and never hang Rosie on a leftover child process.
- Read-only calendar from a secret iCal address: `calendar_events` and a Calendar section
  in the morning brief; Google and Outlook feeds, cached for offline mornings.
- `rosie doctor` checks the hands.
- [Walkthrough](docs/WALKTHROUGH-v1.2.md).

## v1.1.1 (2026-12-06)

- Installer runs Rosie through `python.exe -m rosie`, so Windows 11 Smart App Control
  (which blocks pip's unsigned `rosie.exe`) no longer stops the install. A blocked orb
  installer is explained instead of failing ([SETUP-WINDOWS.md](docs/SETUP-WINDOWS.md)).

## v1.1 "one download" (2026-12-05)

- Every version on `main` becomes a GitHub Release: the orb's Windows installer (built by CI
  on Windows), the Python wheel and source package, and `SHA256SUMS.txt`
  ([decision 0005](docs/decisions/0005-releases.md)).
- `install-windows.ps1 -OrbFromRelease`: download and checksum the orb instead of building
  it, so the laptop needs no Rust or Node.js ([SETUP-WINDOWS.md](docs/SETUP-WINDOWS.md)).
- `rosie update-check`: is a newer release out?
- `release.py`: `notes`, `title`, `checksums`, `verify`; sprint releases are checked
  against their own sprint in the plan.
- CI builds the real orb installer on every push to `dev`.
- [Walkthrough](docs/WALKTHROUGH-v1.1.md).

## v1.0 "chief of staff" (2026-11-29)

- Study coach: timed sessions, weak-subject report, quizzes from your own notes ([COACHES.md](docs/COACHES.md)).
- Training coach: "bench 3x8 at 40 kg" logging (spoken numbers too), progression, stall alerts.
- Both coaches add a Coach section to the morning brief.
- Always-on server option: `rosie server`, Dockerfile, docker-compose with Ollama,
  rosie-vault shared through git ([SERVER.md](docs/SERVER.md)).
- Hardening: daily vault zip backups (last 14), rate limits, core watchdog ([RELIABILITY.md](docs/RELIABILITY.md)).
- `scripts/install-windows.ps1`, [user guide](docs/USER-GUIDE.md), demo GIF from the real orb.
- End-to-end tests: terminal commands, Telegram with a fake Bot API, and core + orb page in a
  real browser; a whole day of the schedule on a fake clock ([TESTING.md](docs/TESTING.md)).
- `scripts/release.py`: one version in every file, and a checklist before tagging.
- CI tags every sprint merge on `main` (`.github/workflows/tag.yml`), including v0.1 to v0.5.
- Identity: emblem, icon set, favicon and wordmark, all drawn by `scripts/brand.py`
  ([BRAND.md](docs/BRAND.md)).
- [Walkthrough](docs/WALKTHROUGH-v1.0.md).

## v0.5 "opens at login" (2026-11-27)

- Tauri 2 + React orb: transparent, always on top, bottom-right above the taskbar.
- WebSocket bridge to the core (`rosie serve`, 127.0.0.1:8765, origin-checked).
- Orb looks: offline, idle, listening, thinking, speaking, nudge, focus, unwell.
- Day Ring: today's blocks as a 24-hour clock, reminder dots, focus during study.
- Command Deck: Allow/Deny for the safety gate, Top 3, Now/Next, streak, countdown,
  transcript, text box, quick log.
- Tray, Ctrl+Space, single instance, start at login, health check on the orb.
- [Walkthrough](docs/WALKTHROUGH-v0.5.md).

## v0.4 "hands-free" (2026-11-26)

- Mic capture with voice activity detection; faster-whisper speech-to-text, `rosie stt-bench`.
- sherpa-onnx voices (`rosie voices`, `rosie say`, default `kokoro-emma`).
- "Hey Rosie" wake word (openWakeWord, plus a spoken-name fallback that needs no training).
- `rosie voice` loop with barge-in; Telegram voice notes in and out.
- [Walkthrough](docs/WALKTHROUGH-v0.4.md).

## v0.3 "daily-usable" (2026-11-26)

- Own SQLite scheduler (decision 0002); reminders with snooze and one follow-up.
- Telegram bot allowlisted to one chat; Windows toasts, routed by presence.
- Morning brief and nightly review.
- [Walkthrough](docs/WALKTHROUGH-v0.3.md).

## v0.2 "she remembers" (2026-11-26)

- rosie-vault layout and git sync; path-guarded vault writer.
- Facts store, tasks in Obsidian Tasks format, search across both vaults.
- Relevant memories and urgent tasks in every reply.
- [Walkthrough](docs/WALKTHROUGH-v0.2.md).

## v0.1 "talks in terminal" (2026-11-25)

- Config (D:\Rosie on Windows), logging with secret masking, local-first LLM client.
- Tool registry, agent loop with step cap, safety gate enforcing `permissions.yaml`.
- `SOUL.md` persona, `rosie chat`, clock and note-reader tools, `rosie doctor`.
- [Walkthrough](docs/WALKTHROUGH-v0.1.md).
