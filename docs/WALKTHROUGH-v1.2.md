# v1.2 walkthrough: "hands"

![Rosie](brand/wordmark.svg)

On Nov 25 you decided what Rosie may do: `web.search` is "allow", and opening apps and
running scripts are "ask". Until v1.2 she had no tool for any of them. Sprint 8 gives her
those hands, plus a read-only calendar for the morning brief. All of it is free, needs no
account or API key, and goes through the safety gate. Builds on [v1.1](WALKTHROUGH-v1.1.md).
Everyday use and setup: [HANDS.md](HANDS.md).

## What works

```text
"search the web for GATE 2027 dates"   -> web_search: DuckDuckGo's plain-HTML results,
                                          8 at most, real links (ads and redirects removed)
"read that first link"                  -> read_webpage: the page as plain text, 12k chars
"open vscode"                           -> open_app: asks you first, then starts it
"run backup-notes"                      -> run_script: asks first; "finished OK in 4.2 s"
                                          plus the end of its output
"what's on my calendar tomorrow?"       -> calendar_events, from your secret iCal address
rosie brief                             -> a Calendar section above Top 3
rosie doctor                            -> checks your apps and scripts exist, the web is
                                          reachable and the calendar downloads
```

## The pieces

```text
src/rosie/web.py     web_search, read_webpage; address checks, pinning, charset handling
src/rosie/pc.py      open_app, run_script; allowlists from rosie.yaml, no shell
src/rosie/ical.py    a small iCal reader: repeats, exceptions, moved events, time zones
src/rosie/doctor.py  "hands" checks
config/rosie.example.yaml  apps:, scripts:, web:, calendar:
```

## Design decisions worth explaining

- **The model picks a name, never a command.** `open_app` and `run_script` offer the
  model your list as a JSON-schema `enum`. It can't pass a path or arguments, and the
  program starts without a shell, so nothing can be read as a command. Both tools have
  tier `system`, which the permissions file can never lower to "allow".
- **A link the model chooses is untrusted.** A page Rosie read could suggest one, so
  `read_webpage` refuses `localhost` (Ollama, the orb bridge), the router, any private
  or link-local address, and checks every redirect hop again. It then **connects to the
  address it checked**, sending the real site name in `Host` and to TLS. Without that, a
  name could pass the check and then resolve to `127.0.0.1` for the real connection
  (DNS rebinding). Interview line: "time of check vs time of use".
- **Wait for the script, not its children.** Output goes to a temporary file rather than
  a pipe. Reading a pipe waits until *every* process holding it exits, so a `.bat` that
  starts a program and exits would have hung Rosie with no time limit. On timeout the
  whole process tree is killed.
- **Own iCal parser instead of a dependency.** About 550 lines covering what Google and
  Outlook really send: folded lines, quoted parameters, IANA and Windows time-zone names,
  all-day and overnight events, `RRULE` (daily, weekly with `BYDAY`/`WKST`, monthly,
  yearly, `INTERVAL`, `COUNT`, `UNTIL`), `EXDATE` and moved occurrences. A rule it can't
  follow shows only its first occurrence rather than a guess. One malformed event is
  skipped and logged; it never breaks the brief.
- **Secrets stay in `.env`.** The calendar's iCal address works like a password, so
  rosie.yaml only names the variable that holds it (`ics_url_env`), like API keys.
- **Free and polite.** DuckDuckGo's HTML page needs no key. Searches and page reads share
  one limit (10 a minute) so a looping model can't hammer anyone.

## Reviewed before release

Before tagging, the Sprint 8 code got a fresh review, which found seven problems. All
were fixed and tested first (Dec 8): `run_script` could wait forever on a child process;
DNS rebinding; one bad calendar event broke the whole brief; Outlook's quoted time zones
dropped events and Windows zone names showed at the wrong hour; `WKST` was ignored; and
pages and script output were decoded as UTF-8 only.

## Try it (after exams)

1. Optional: list apps and scripts in `D:\Rosie\config\rosie.yaml` (examples in
   [HANDS.md](HANDS.md)).
2. Optional: put your Google Calendar's *secret address in iCal format* in `.env` as
   `ROSIE_CALENDAR_ICS=...` and add `calendar: {ics_url_env: ROSIE_CALENDAR_ICS}`.
3. `rosie doctor`, then ask her "search the web for ..." in chat or on Telegram.
