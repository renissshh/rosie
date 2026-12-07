# Rosie's hands: the web and your PC

Sprint 8 gives Rosie tools for the actions you allowed on Nov 25
(`config/permissions.yaml`, decision 0001). Every one goes through the safety gate.

| Tool | Permission | What it does |
| --- | --- | --- |
| `web_search` | `web.search: allow` | Searches the web and gives Rosie titles, links and snippets |
| `read_webpage` | `web.search: allow` | Reads one public page as plain text (for example a search result) |
| `open_app` | `pc.open_app: ask` | Opens an app from your `apps:` list, after you say yes |
| `run_script` | `pc.run_script: ask` | Runs a script from your `scripts:` list, after you say yes, and reports how it went |

## Web search

"Search the web for the GATE 2027 exam dates", "what's new in Python 3.14?"

- **Free, no account, no key.** Rosie asks DuckDuckGo's plain-HTML results page
  (`html.duckduckgo.com/html/`) and reads the result list. Nothing else from the page is
  kept, and nothing is sent except the search words.
- **Limits.** At most `web.max_per_minute` searches and page reads a minute (default 10),
  up to 8 results a search, snippets cut to 300 characters. If DuckDuckGo refuses (it
  answers `202` when it sees too many requests), Rosie says so instead of retrying.
- **Turn it off** with `web: {enabled: false}` in `config/rosie.yaml`: the tool is then
  not offered to the model at all.

```yaml
web:
  enabled: true
  max_per_minute: 10
  timeout_s: 15
```

## Reading a page

"Read that Wikipedia link and give me the 3NF definition."

Rosie fetches the page, drops scripts, styles, menus and footers, and reads the rest as
plain text (headings kept, at most 12,000 characters). She cites the link she read.

What she refuses, because the model picks the link and a page could suggest a bad one:

- anything but `http://` and `https://` (no `file://`, so no files from your PC);
- **private and local addresses**: `localhost` (Ollama, the orb bridge), your router
  (`192.168.x.x`), `10.x`, link-local and cloud metadata addresses. The site name is
  looked up first and *every* address it gives must be public;
- links with a user name or password in them;
- redirects to any of the above: every hop is checked again (at most 5 hops);
- PDFs, images and downloads (only HTML and plain text), and anything over 2 MB.

Page reads count against the same `web.max_per_minute` as searches. A refused link
doesn't use up the limit.

Known limit: the name is looked up once by Rosie and again by the HTTP client. A site
that changes its address between the two lookups (DNS rebinding) could slip through. For
a personal assistant that only reads pages, that's an accepted risk; the fix would be
connecting to the checked address directly.

## Opening apps

"Open VS Code", "open Obsidian". List the apps in `config/rosie.yaml`:

```yaml
apps:
  notepad: notepad.exe                       # on PATH: just the name
  vscode: "C:/Users/<you>/AppData/Local/Programs/Microsoft VS Code/Code.exe"
  notes: ["C:/Windows/notepad.exe", "D:/Rosie/scratch.txt"]   # program + fixed arguments
```

- **Allowlist only.** The model is given your app *names* as the only allowed values. It
  never supplies a path, a command or an argument, so "open cmd" or a name with `;` in it
  is refused before anything runs.
- **No shell.** The program is started directly (`subprocess.Popen` with a list), detached
  so it stays open after Rosie stops.
- **Asks every time**, in the terminal, the Command Deck or Telegram:
  `Rosie wants to open one of the user's allowlisted apps ...: open_app(name='vscode')`. The tool's tier is `system`, so even `pc.open_app: allow` in
  permissions.yaml would still ask.
- **No apps listed, no tool**: the model isn't told it can open anything.
- A wrong path gives a clear error ("doesn't exist; fix the path in rosie.yaml").

## Running scripts

"Run the backup", "run git-pull-notes". Same rules as apps, plus a time limit:

```yaml
scripts:
  backup-notes:
    command: ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", "D:/Rosie/scripts/backup.ps1"]
    cwd: "D:/Rosie"        # optional: the folder it runs in
    timeout_s: 120         # optional, default 60, at most 3600
```

- **The command is a list**, run without a shell. Write `["powershell", "-File", ...]`,
  not one string. The model only chooses the name; it can't add arguments.
- **Asks every time** (`pc.run_script: ask`, tier `system`).
- **Time limit.** When `timeout_s` passes, Rosie stops the script *and everything it
  started* (`taskkill /T` on Windows), so a stuck script can't hang her.
- **What comes back:** "backup-notes finished OK in 4.2 s" (or "failed (exit code 1)" or
  "was stopped after its 120 s limit") plus the last 3,000 characters of its output,
  errors included.
