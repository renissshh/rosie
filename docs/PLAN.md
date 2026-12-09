# Rosie build plan (source of truth for nightly sessions)

Model: agile, six 1-week sprints, one build session per night (11:31 PM to 3:30 AM IST).
Started: **Nov 25, 2026**. v1.0 tagged Nov 29, 2026. Sprint 7 (v1.1) added Dec 5. Sprint 8 (v1.2) added Dec 7.
Full design doc: https://claude.ai/artifact/3t85cRBHCQbzeY97eMX55X

Rules for every night:
- Work on `dev`. At least 5 commits, each a real unit (code + test + docs). Never pad.
- `ruff check`, `ruff format --check`, `pytest` must pass before every commit.
- End with `docs/devlog/YYYY-MM-DD.md`: done / blocked / needs-you.
- Night 7 of each sprint: merge `dev` into `main`, tag `v0.N`.
- If an item is already done, take the next one. If a night runs out, note where it stopped.
- Items marked **[needs you]** wait in the devlog until the user does them. Never block a night on them; move to the next item.
- The user has MCA exams until Dec 23: keep needs-you items to a minimum before then.

Status legend: `[x]` done, `[ ]` to do.

## Sprint 1: Foundation (Nov 25 to Dec 1) -> v0.1 "talks in terminal"
- [x] Scaffold, pyproject, ruff, pytest, CI (Ubuntu + Windows)
- [x] Config loader (YAML + env, D:\Rosie on Windows, vault-overlap guard)
- [x] Logging with secret masking
- [x] LLM client: OpenAI-compatible, local Ollama first, free-tier fallback
- [x] Tool registry (JSON-schema tools, typed handlers)
- [x] Agent loop with step cap and tool-call log
- [x] Safety gate: enforce `config/permissions.yaml` (allow / ask / deny, fail closed) + tests. Decisions: docs/decisions/0001
- [x] `config/SOUL.md` persona + system prompt builder
- [x] Terminal chat (`rosie chat`) with conversation history
- [x] First tools: current time/date, read a note from the user vault
- [x] Windows setup guide (`docs/SETUP-WINDOWS.md`) + `rosie doctor` **[needs you: run it after exams]**
- [x] Merge, tag v0.1, walkthrough doc (`docs/WALKTHROUGH-v0.1.md`)

## Sprint 2: Memory + vault (Dec 2 to Dec 8) -> v0.2 "she remembers"
- [x] rosie-vault layout: daily/ tasks/ memory/ study-log/ training-log/ + git sync
- [x] Vault writer with path guard; tests prove no writes outside rosie-vault
- [x] Facts store: remember / update / forget (markdown + SQLite index)
- [x] Tasks: add / list / complete, due dates, priorities
- [x] Read-only index of the user's vault; search across both vaults
- [x] Context builder: relevant memories in every reply
- [x] Merge, tag v0.2, walkthrough doc (`docs/WALKTHROUGH-v0.2.md`)

## Sprint 3: Reminders + Telegram (Dec 9 to Dec 15) -> v0.3 "daily-usable"
- [x] Scheduler, persisted jobs (own SQLite scheduler instead of APScheduler: docs/decisions/0002)
- [x] Reminders: one-off, recurring, snooze, one follow-up then log skipped
- [x] Telegram bot allowlisted to one chat id (`docs/SETUP-TELEGRAM.md`) **[needs you: BotFather token in .env]**
- [x] Windows desktop notifications; route desktop vs Telegram by presence
- [x] Morning brief (Top 3, schedule, overdue, one avoided task)
- [x] Nightly review (3 questions -> daily/, drafts tomorrow)
- [x] Merge, tag v0.3, walkthrough doc (`docs/WALKTHROUGH-v0.3.md`)

## Sprint 4: Voice (Dec 16 to Dec 22) -> v0.4 "hands-free"
- [x] Mic capture + voice activity detection
- [x] Speech-to-text (faster-whisper) + latency benchmark (`rosie stt-bench`)
- [x] Text-to-speech (sherpa-onnx), choose Rosie's voice (default `kokoro-emma`; audition with `rosie say`)
- [x] "Hey Rosie" wake word: openWakeWord + spoken-name fallback (`docs/VOICE.md`) **[needs you: voice samples + training, after exams]**
- [x] Wake -> listen -> think -> speak loop, barge-in (`rosie voice`)
- [x] Telegram voice notes in/out
- [x] Merge, tag v0.4, walkthrough doc (`docs/WALKTHROUGH-v0.4.md`)

## Sprint 5: Orb UI + autostart (Dec 23 to Dec 29) -> v0.5 "opens at login"
- [x] Tauri 2 + React shell, transparent always-on-top window
- [x] WebSocket bridge to the Python core (sidecar)
- [x] Orb states: idle, listening, thinking, speaking, nudge, focus
- [x] Day Ring: today's blocks drawn live from the schedule
- [x] Command Deck: brief cards, text box, transcript, quick log
- [x] Autostart at login, health check, tray, Ctrl+Space
- [x] Merge, tag v0.5, walkthrough doc (`docs/WALKTHROUGH-v0.5.md`)

## Sprint 6: Coaches + ship (Dec 30 to Jan 5) -> v1.0
- [x] Study coach: sessions, weak-subject detection, quizzes from notes
- [x] Training coach: voice set logging, progression, stall alerts
- [x] Always-on server option (Docker) sharing rosie-vault via git
- [x] Identity: emblem SVG, icons, wordmark, drawn by `scripts/brand.py` (`docs/BRAND.md`, decision 0004; Day Ring orb approved Nov 29)
- [x] Hardening: error recovery, vault backups, rate limits
- [x] Windows installer script, user guide, demo GIF
- [x] Final tests: end to end in the terminal, on Telegram and in the browser; a whole day on a fake clock; release check (`docs/TESTING.md`)
- [x] Merge, tag v1.0, walkthrough doc (`docs/WALKTHROUGH-v1.0.md`)

## Sprint 7: One download (Dec 5) -> v1.1 "one download"
Added after v1.0: Rosie worked, but getting the orb meant installing Rust and Node.js and
building it on the laptop. This sprint makes every release downloadable from GitHub.
- [x] `release.py notes`: GitHub release notes from the CHANGELOG section, links pinned to the tag
- [x] `release.py checksums`: SHA256SUMS.txt for the release files, and `verify`
- [x] Release workflow: orb installer (Windows runner) + wheel, published as a GitHub Release
- [x] `rosie update-check`: tells you when a newer release is out
- [x] `install-windows.ps1 -OrbFromRelease`: download + checksum the orb installer, no Rust/Node
- [x] Merge, tag v1.1, walkthrough doc (`docs/WALKTHROUGH-v1.1.md`), first GitHub Release

## Sprint 8: Hands (Dec 7 to Dec 13) -> v1.2 "hands"
Added after v1.1, from the permissions you chose on Nov 25: `web.search` is "allow" and
`pc.open_app` / `pc.run_script` are "ask", but Rosie had no tool for any of them yet.
This sprint gives her those hands, all free and local, all through the safety gate.
- [x] `web_search` tool: DuckDuckGo HTML results, no key, rate-limited (`docs/HANDS.md`)
- [x] `read_webpage` tool: one page as plain text; http(s) only, private addresses refused
- [x] `open_app` tool: apps you list in `rosie.yaml` only, asks first (`pc.open_app`)
- [x] `run_script` tool: scripts you list only, no shell, timeout, asks first (`pc.run_script`)
- [x] Calendar, read only: today's events from an iCal address in the brief and on request **[needs you: secret iCal address in .env]**
- [x] `rosie doctor` checks the hands: listed apps and scripts exist, web reachable
Before the merge, a fresh review of the Sprint 8 code (Dec 8) found these; fixed first:
- [x] `run_script` waits for the script, never its leftover children (no hang past the limit)
- [x] `read_webpage` connects only to the address it checked (no DNS rebinding to localhost)
- [x] A bad calendar event is skipped; it never breaks the morning brief
- [x] iCal: quoted parameters containing ":" (Outlook TZIDs), `WKST`, Windows time-zone names
- [x] Text encodings: a page's own charset; script output in the Windows code page
- [x] Merge, tag v1.2, walkthrough doc (`docs/WALKTHROUGH-v1.2.md`)

## Hardening 1 (Dec 9) -> v1.2.1
No new sprint chosen yet, so this is review-and-fix only. A fresh, independent review of the
Sprint 1 to 6 code (never reviewed before) found these. Each is fixed with a test first.
- [x] Scheduler: two Rosie processes can't fire one job twice; a crash mid-run retries; the tick loop survives database errors
- [x] Reminders: a failed notification never loses the reminder (follow-up is set first)
- [x] Tasks: one bad date in the file can't break every task feature; markers typed in a title can't fake a due date or priority; completing ticks exactly one task
- [x] Secrets: masked in exception tracebacks and in `tool_calls.jsonl`; Groq (`gsk_`) and Hugging Face (`hf_`) keys
- [x] `permissions.yaml` with a list or map value fails closed instead of crashing
- [x] Vault overlap guard follows symlinks/junctions; vault paths refuse Windows stream names (`a:b`), reserved names (`CON`), trailing dots and spaces
- [x] Repeating reminders: the first run matches the repeat days; no double run when clocks go back (DST zones)
- [x] Nightly review: "2.5 km" and "1,500" are not split into separate tasks
- [x] Prompt-injected pages can't make Rosie send your notes out: a link she builds herself needs a yes (`web.new_link`)
- [x] No lost lines when Telegram, the scheduler and the orb write one note at once; memory index rebuilds in one transaction
- [x] CHANGELOG and version bump for v1.2.1 (on `dev`, CI green)
- [ ] Merge, tag v1.2.1 **[needs you: a yes]** (not a planned sprint, so the nightly run did not release it on its own)
