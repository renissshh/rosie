"""Web search for Rosie: free, keyless, and only when a reply needs it.

    web_search("DBMS normalization 3NF example")

Uses DuckDuckGo's HTML results page (https://html.duckduckgo.com/html/), which needs no
account or API key, so it stays free like the rest of Rosie. The page is parsed with the
standard library's HTMLParser; nothing is scraped beyond the result list.

Limits, so a looping model can't hammer anyone:
- at most `web.max_per_minute` searches a minute (default 10), shared by all chats;
- at most 8 results per search, each snippet cut to 300 characters.

Permission: the `web.search` action in config/permissions.yaml (the user chose "allow").
"""

from __future__ import annotations

from dataclasses import dataclass
from html.parser import HTMLParser
from urllib.parse import parse_qs, urlparse

import httpx

from rosie.ratelimit import RateLimiter
from rosie.tools import ToolError, ToolRegistry

SEARCH_URL = "https://html.duckduckgo.com/html/"
USER_AGENT = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) Rosie personal assistant"
MAX_RESULTS = 8
MAX_SNIPPET = 300


@dataclass(frozen=True)
class SearchResult:
    title: str
    url: str
    snippet: str


def _real_url(href: str) -> str | None:
    """DuckDuckGo wraps links as //duckduckgo.com/l/?uddg=<real url>. Unwrap them.

    Ads go through /y.js and are dropped (None). Plain links pass through unchanged.
    """
    if href.startswith("//"):
        href = "https:" + href
    parsed = urlparse(href)
    if parsed.netloc.endswith("duckduckgo.com"):
        if parsed.path.startswith("/y.js"):
            return None
        target = parse_qs(parsed.query).get("uddg")
        return target[0] if target else None
    return href if parsed.scheme in {"http", "https"} else None


class _ResultParser(HTMLParser):
    """Collects (title, href, snippet) from DuckDuckGo's result__a / result__snippet tags."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.rows: list[dict[str, str]] = []
        self._field: str | None = None  # "title" or "snippet" while inside that tag
        self._tag: str | None = None
        self._depth = 0

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if self._field is not None:
            if tag == self._tag:
                self._depth += 1
            return
        classes = (dict(attrs).get("class") or "").split()
        if tag == "a" and "result__a" in classes:
            self.rows.append({"title": "", "href": dict(attrs).get("href") or "", "snippet": ""})
            self._field, self._tag, self._depth = "title", tag, 0
        elif "result__snippet" in classes and self.rows:
            self._field, self._tag, self._depth = "snippet", tag, 0

    def handle_endtag(self, tag: str) -> None:
        if self._field is not None and tag == self._tag:
            if self._depth == 0:
                self._field = self._tag = None
            else:
                self._depth -= 1

    def handle_data(self, data: str) -> None:
        if self._field is not None:
            self.rows[-1][self._field] += data


def _clean(text: str) -> str:
    return " ".join(text.split())


def parse_results(html: str, limit: int = MAX_RESULTS) -> list[SearchResult]:
    parser = _ResultParser()
    parser.feed(html)
    results: list[SearchResult] = []
    seen: set[str] = set()
    for row in parser.rows:
        url = _real_url(row["href"])
        title = _clean(row["title"])
        if not url or not title or url in seen:
            continue
        seen.add(url)
        snippet = _clean(row["snippet"])
        if len(snippet) > MAX_SNIPPET:
            snippet = snippet[: MAX_SNIPPET - 3].rstrip() + "..."
        results.append(SearchResult(title, url, snippet))
        if len(results) >= limit:
            break
    return results


class WebSearch:
    def __init__(self, http: httpx.Client, limiter: RateLimiter | None = None) -> None:
        self.http = http
        self.limiter = limiter or RateLimiter(10, 60.0)

    def search(self, query: str, max_results: int = 5) -> list[SearchResult]:
        query = query.strip()
        if not query:
            raise ToolError("give something to search for")
        if len(query) > 300:
            raise ToolError("that search is too long; keep it under 300 characters")
        if not self.limiter.allow():
            wait = round(self.limiter.retry_after())
            raise ToolError(f"too many searches this minute; try again in {wait} s")
        limit = max(1, min(max_results, MAX_RESULTS))
        try:
            response = self.http.post(
                SEARCH_URL,
                data={"q": query, "kl": "wt-wt"},
                headers={"User-Agent": USER_AGENT},
            )
        except httpx.HTTPError as exc:
            raise ToolError(f"couldn't reach the search engine ({exc.__class__.__name__})") from exc
        if response.status_code != 200:
            # DuckDuckGo answers 202 with a challenge page when it sees too many requests.
            raise ToolError(f"the search engine refused the search ({response.status_code})")
        return parse_results(response.text, limit)


def format_results(query: str, results: list[SearchResult]) -> str:
    if not results:
        return f"No web results for '{query}'."
    lines = [f"Web results for '{query}':"]
    for n, r in enumerate(results, 1):
        lines.append(f"{n}. {r.title}\n   {r.url}" + (f"\n   {r.snippet}" if r.snippet else ""))
    return "\n".join(lines)


def register_web_tools(registry: ToolRegistry, search: WebSearch) -> None:
    @registry.tool(
        "web_search",
        "Search the web. Use for current facts, news, docs or anything not in the vaults. "
        "Cite the links you use.",
        tier="read",
        action="web.search",
        parameters={
            "type": "object",
            "properties": {
                "query": {"type": "string", "description": "What to search for"},
                "max_results": {
                    "type": "integer",
                    "description": f"How many results, 1 to {MAX_RESULTS} (default 5)",
                },
            },
            "required": ["query"],
        },
    )
    def _web_search(query: str, max_results: int = 5) -> str:
        return format_results(query, search.search(query, max_results))
