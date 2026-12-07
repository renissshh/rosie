# Rosie's hands: the web and your PC

Sprint 8 gives Rosie tools for the actions you allowed on Nov 25
(`config/permissions.yaml`, decision 0001). Every one goes through the safety gate.

| Tool | Permission | What it does |
| --- | --- | --- |
| `web_search` | `web.search: allow` | Searches the web and gives Rosie titles, links and snippets |
| `read_webpage` | `web.search: allow` | Reads one public page as plain text (for example a search result) |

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
