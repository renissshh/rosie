# v1.0 walkthrough: "chief of staff"

![Rosie](brand/wordmark.svg)

Sprint 6 turns Rosie from a helper into a coach: she now notices what you're
neglecting in your studies and where your training has stalled, can keep working while
the laptop is closed, protects your data on her own, installs with one script, is
tested end to end the way you use her, and has her own emblem and icons. Builds on [v0.5](WALKTHROUGH-v0.5.md). Everyday
use: [USER-GUIDE.md](USER-GUIDE.md).

## What works

```text
07:30  morning brief            -> ... Coach: "OS last studied 9 days ago; squat has
                                   stalled at 60 kg: deload to 55 kg or try a new rep range"
19:00  "start studying DBMS"    -> timer starts (survives a restart)
19:52  "done"                   -> "- 19:00 DBMS (52 min)" in study-log/
       "quiz me on DBMS"        -> five questions from your own DBMS note, then a score
18:10  "bench 3x8 at 40 kg"     -> "- 18:10 Bench press 3x8 @ 40 kg" in training-log/,
                                   plus "add 2.5 kg next time" once you own the weight
03:00  (asleep)                 -> rosie-vault zipped to D:\Rosie\backups (newest 14 kept)
laptop closed                   -> the always-on server answers Telegram and sends the brief
```

## The pieces

```text
src/rosie/study.py, training.py     plain code reads the logs; the agent words the advice
src/rosie/quiz.py                   quiz questions from your own notes (read only)
rosie server + Dockerfile           Telegram, reminders, brief/review, vault sync every 10 min
src/rosie/backup.py, ratelimit.py   daily zips, 20 messages a minute, cloud quota guard
orb watchdog (Rust)                 restarts a crashed core, at most 5 times in 10 minutes
scripts/install-windows.ps1         one script, safe to run twice; -Orb and -Voice options
scripts/release.py, tag.yml         one version everywhere, a checklist, tags made by CI
scripts/brand.py                    emblem, icons, favicon and wordmark from one set of shapes
tests/e2e, tests/test_whole_day.py  terminal, Telegram and browser end to end; a fake-clock day
```

Details: [COACHES.md](COACHES.md), [SERVER.md](SERVER.md),
[RELIABILITY.md](RELIABILITY.md), [TESTING.md](TESTING.md).

## Identity

<img src="brand/emblem.svg" alt="Rosie's emblem" width="120" align="right">

The emblem is the orb you approved: a dark core with the teal inner ring, and the Day
Ring around it with college (blue), gym (pink) and study (teal) blocks and the clock
hand. Tray, taskbar and installer icons, the orb page's favicon and the wordmark all
come from it. `scripts/brand.py` draws every file from one list of shapes, as SVG for
the docs and with Pillow for the app's PNG and ICO files; at 32 px and below a simpler,
thicker mark takes over so the tray icon stays readable. Details:
[BRAND.md](BRAND.md), [decision 0004](decisions/0004-identity.md).

## Design decisions worth explaining

| Decision | Why |
| --- | --- |
| Coaches are plain code, not prompts | The numbers (minutes per subject, top weight per session) must be right every time and testable; the LLM only turns them into a sentence |
| "Needs attention" = never, a week ago, or under half the average | Three rules you can say out loud and check by hand; worst first so the brief stays short |
| Progression and stall rules per exercise | Classic linear progression (+2.5 kg, +5 kg for big lower-body lifts) with a 90% deload: simple, safe for a beginner, easy to explain |
| Nothing logged means nothing said | A coach that nags about an empty log gets switched off |
| The server shares rosie-vault through git ([decision 0003](decisions/0003-always-on-server.md)) | No new database or service; every change stays undoable; one config line (`clock: server`) decides who sends the brief |
| Backups as zips beside git | Git protects against bad edits, the zips against a broken repository; written under a temporary name so a crash never leaves half a backup |
| Rate limits before the LLM is called | A runaway loop can't burn the free cloud quota or flood the agent |
| End-to-end tests with fakes at the edges | A fake model and a fake Bot API make the real wiring testable on CI with no token and no network |
| Identity drawn from code, not a design tool | Free, reviewable in a diff, one colour change instead of re-exporting nine files; a test fails if an icon is edited by hand or the colours drift from the orb's |
| Tags made by CI, checked by `release.py check` | The build environment can't push tags; GitHub can. The check refuses mismatched versions, a missing changelog section or walkthrough, broken doc links and, for v1.0, any unfinished plan item |

## Needs you (after exams, optional)

- Run `scripts\install-windows.ps1 -Orb` (and `-Voice` for hands-free), then `rosie doctor`
- Add your real `subjects`, `day_blocks` and `countdowns` to `config/rosie.yaml`
- Optional: the always-on server ([SERVER.md](SERVER.md)) if you want Telegram while the
  laptop sleeps
