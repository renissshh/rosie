# Architecture (v0.4, updated each sprint)

Tours: [v0.1 one message end to end](WALKTHROUGH-v0.1.md), [v0.2 memory, tasks, search](WALKTHROUGH-v0.2.md), [v0.3 reminders, brief, review, Telegram](WALKTHROUGH-v0.3.md), [v0.4 voice](WALKTHROUGH-v0.4.md).

```
 Laptop: orb + voice        LLM API (Ollama local / free-tier cloud)        Phone: Telegram
          \                              |                                     /
           +-------------------->  Agent loop + safety gate  <-----------------+
                                         |
              +------------+-------------+--------------+
              |            |             |              |
            Tools      Scheduler       Memory       Vault guard
                                         |              |
                                 user vault (RO)    rosie-vault (RW, git-synced)
```

## Modules today

| Module | Responsibility |
| --- | --- |
| `rosie.config` | Defaults < `rosie.yaml` < `ROSIE_*` env. `D:\Rosie` on Windows. Refuses overlapping vaults. |
| `rosie.logging_setup` | Console + rotating file log; masks tokens and API keys. |
| `rosie.llm` | One OpenAI-compatible client for Ollama and cloud; `FallbackLLM` is local-first. |
| `rosie.tools` | Tool registry: JSON-schema arguments, risk tier per tool. |
| `rosie.agent` | Agent loop: LLM -> tools -> LLM, step cap (`max_agent_steps`), gate before every call, JSON-lines tool-call log. |
| `rosie.safety` | Safety gate: enforces `config/permissions.yaml` (allow / ask / deny), tier floor for external/system tools, fails closed. |
| `rosie.prompt` | System prompt = `SOUL.md` persona + current IST time + available tools. `D:\Rosie\SOUL.md` overrides `config/SOUL.md`. |
| `rosie.chat` | `rosie chat`: history kept per session (trimmed by whole turns), yes/no prompt for the gate, friendly message when Ollama is down. |
| `rosie.builtin_tools` | `get_datetime` (IST clock) and `read_note` (user vault, read only, path-guarded, finds notes by name). |
| `rosie.doctor` | `rosie doctor`: checks Python, `D:\Rosie`, Ollama + model, fallback key (name only), vault, permissions, and the hands (apps, scripts, calendar; web and calendar download only when run as `rosie doctor`). |
| `rosie.vault` | rosie-vault layout (daily/ tasks/ memory/ study-log/ training-log/) and git sync: commit as "Rosie", pull --rebase, push; offline keeps the local commit. |
| `rosie.vault_writer` | The only writer: notes in rosie-vault only (no `..`, absolute, drive, UNC, symlink escapes, `.git`, non-`.md`), atomic writes. |
| `rosie.memory` | Facts: one markdown file per topic in `memory/`, Obsidian block ids (`^a1b2c3`), rebuildable SQLite FTS5 index; remember / update / forget / recall tools. |
| `rosie.tasks` | Tasks in `tasks/tasks.md`, Obsidian Tasks format (⏫🔼🔽 priority, 📅 due, ✅ done); due dates like "friday" or "in 3 days"; add / list / complete tools. |
| `rosie.search` | FTS5 index of both vaults in `D:\Rosie\index\notes.db`, refreshed incrementally by size/mtime; `search_notes` tool with snippets. |
| `rosie.context` | Before each reply: facts matching the message (max 5) + tasks due today/overdue go into the system prompt; failures only drop the context. |
| `rosie.scheduler` | Jobs in SQLite (once, daily, weekly, every N min), IST recurrence, missed runs merged, crash-isolated handlers. See decision 0002. |
| `rosie.reminders` | One-off and repeating reminders ("tomorrow 7am", "weekdays"); fire, one follow-up after 15 min, then "skipped" goes to today's daily note; done / snooze / cancel. |
| `rosie.telegram` | Bot API over HTTPS long polling (no open port), one allowlisted chat, yes/no questions in the chat, reminders delivered there; errors never include the token. |
| `rosie.notify` | Windows toast (built-in PowerShell + WinRT, text via env vars) when you're at the laptop, Telegram when idle > 5 min, each the other's fallback. |
| `rosie.brief` | Morning brief at `brief_time`: Top 3, today's reminders, overdue, one avoided task (open 3+ days); written to the daily note, short version notified. `rosie brief` prints it. |
| `rosie.review` | Nightly review at `review_time`: 3 questions (Telegram or `rosie review`), answers + completed tasks to today's note, tomorrow's top 3 drafted as tasks and a "Draft plan" in tomorrow's note. |
| `rosie.audio` | 16 kHz mono 30 ms frames; `EnergyVAD` (adaptive noise floor), `UtteranceDetector` (start after 90 ms, 300 ms pre-roll, end after 800 ms pause, 15 s cap), WAV helpers, `Microphone` via optional sounddevice. |
| `rosie.stt` | faster-whisper on CPU (int8, beam 1, `base.en`), models in `D:\Rosie\models`; `rosie stt-bench` reports latency, real-time factor and word error rate. |
| `rosie.tts` | sherpa-onnx voices (Kokoro, Piper), default British "kokoro-emma"; models downloaded once to `D:\Rosie\models` with tarfile's safe filter; `rosie voices`, `rosie say`. |
| `rosie.wakeword` | "Hey Rosie": openWakeWord model (80 ms chunks, threshold, cooldown) or, untrained, the spoken-name fallback (transcribe utterance, wake if it starts with her name, keep the rest as the request). |
| `rosie.voice_loop` | `rosie voice`: idle -> listening -> thinking -> speaking state machine fed 30 ms frames; 6 s listen timeout; barge-in after ~180 ms of loud speech while she talks; state callback for the orb. |
| `rosie.web` | `web_search` (DuckDuckGo HTML, no key, rate-limited) and `read_webpage` (public http(s) pages only: every redirect hop's addresses must be global; 2 MB in, 12k chars out). docs/HANDS.md |
| `rosie.pc` | `open_app` / `run_script`: names from the `apps:` / `scripts:` allowlists only (schema enum), no shell, tier `system` (always asks); scripts time out and their whole process tree is killed. |
| `rosie.ical` | Read-only calendar from an iCal address (in `.env`) or file: own RFC 5545 subset parser with recurrence, cached last good copy, `calendar_events` tool and the brief's Calendar section. |
| `rosie.voice_notes` | Telegram voice notes: OGG/Opus -> 16 kHz PCM for speech-to-text and Rosie's replies -> OGG/Opus voice bubbles, via PyAV. |

## Invariants (each one has a test)

1. Rosie never writes outside `rosie-vault`. (config overlap guard; `read_note` resolves paths and refuses anything outside the user vault; `VaultWriter` refuses every path outside rosie-vault, tested against 15 escape attempts)
2. Secrets never reach logs.
3. The cloud model is only called when the local model fails.
4. Denied actions never run, even if the model requests them directly; unknown actions and a broken policy file mean "ask".
5. Rosie starts no program and runs no script that isn't named in `rosie.yaml`, never through a shell, and never without asking. (`tests/test_pc.py`: unlisted names refused before anything runs; the "system" tier asks even if the YAML says allow)
6. Rosie's web reading never reaches this PC or the home network: `localhost`, private, link-local and IPv4-mapped addresses are refused, also when a public page redirects there, and the connection goes to the address that was checked, never a second lookup. (`tests/test_web.py`)
