# Rosie's hands: the web and your PC

Sprint 8 gives Rosie tools for the actions you allowed on Nov 25
(`config/permissions.yaml`, decision 0001). Every one goes through the safety gate.

| Tool | Permission | What it does |
| --- | --- | --- |
| `web_search` | `web.search: allow` | Searches the web and gives Rosie titles, links and snippets |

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
