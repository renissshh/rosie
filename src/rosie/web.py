"""Web search and page reading for Rosie: free, keyless, and only when a reply needs it.

    web_search("DBMS normalization 3NF example")
    read_webpage("https://en.wikipedia.org/wiki/Third_normal_form")

Uses DuckDuckGo's HTML results page (https://html.duckduckgo.com/html/), which needs no
account or API key, so it stays free like the rest of Rosie. The page is parsed with the
standard library's HTMLParser; nothing is scraped beyond the result list.

Limits, so a looping model can't hammer anyone:
- at most `web.max_per_minute` searches and page reads a minute (default 10), shared;
- at most 8 results per search, each snippet cut to 300 characters;
- a page is read only over http(s), only from public addresses (never localhost, the
  router or anything else on the home network), at most 2 MB, given back as at most
  12,000 characters of plain text.

Permission: the `web.search` action in config/permissions.yaml (the user chose "allow").
"""

from __future__ import annotations

import ipaddress
import os
import re
import socket
from collections.abc import Callable
from dataclasses import dataclass
from html.parser import HTMLParser
from urllib.parse import parse_qs, urljoin, urlparse

import httpx

from rosie.ratelimit import RateLimiter
from rosie.tools import ToolError, ToolRegistry

SEARCH_URL = "https://html.duckduckgo.com/html/"
USER_AGENT = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) Rosie personal assistant"
MAX_RESULTS = 8
MAX_SNIPPET = 300
MAX_PAGE_BYTES = 2_000_000
MAX_PAGE_CHARS = 12_000  # same budget as a vault note: safe for an 8B model
MAX_REDIRECTS = 5
TEXT_TYPES = {"text/html", "application/xhtml+xml", "text/plain"}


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


# ---- reading one page -------------------------------------------------------------

Resolver = Callable[[str], list[str]]


def resolve_host(host: str) -> list[str]:
    """Every address a host name resolves to (IPv4 and IPv6)."""
    try:
        infos = socket.getaddrinfo(host, None, proto=socket.IPPROTO_TCP)
    except (socket.gaierror, UnicodeError) as exc:
        raise ToolError(f"couldn't find the site '{host}'") from exc
    return sorted({str(info[4][0]) for info in infos})


def public_address(url: str, resolve: Resolver = resolve_host) -> str:
    """The address to connect to for `url`, after refusing anything not public.

    Only http(s) links to public internet addresses pass. The model chooses the link, and
    a page it read could suggest one, so this stops it from reaching the PC itself
    (Ollama on localhost, the orb bridge) or the home network (the router's admin page).
    Every address the name resolves to must be public.
    """
    parsed = urlparse(url.strip())
    if parsed.scheme not in {"http", "https"}:
        raise ToolError("only http:// and https:// links can be read")
    if not parsed.hostname:
        raise ToolError("that link has no site name")
    if parsed.username or parsed.password:
        raise ToolError("links with a user name or password in them are not read")
    host = parsed.hostname
    try:
        addresses = [str(ipaddress.ip_address(host))]
    except ValueError:
        addresses = resolve(host)
    if not addresses:
        raise ToolError(f"couldn't find the site '{host}'")
    for address in addresses:
        ip = ipaddress.ip_address(address.split("%")[0])  # drop an IPv6 zone like %eth0
        if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped is not None:
            ip = ip.ipv4_mapped  # ::ffff:127.0.0.1 is 127.0.0.1 (Python 3.11 misses this)
        if not ip.is_global or ip.is_multicast:
            raise ToolError(
                f"'{host}' is a private or local address; Rosie only reads public sites"
            )
    return addresses[0].split("%")[0]


def check_public_url(url: str, resolve: Resolver = resolve_host) -> str:
    """The link itself, if `public_address` lets it through."""
    public_address(url, resolve)
    return url.strip()


def pinned_request(url: str, address: str) -> tuple[str, dict[str, str], dict[str, str]]:
    """(url, headers, extensions) that connect to `address` but still ask for `url`'s site.

    Checking a name and then letting the HTTP library look it up again leaves a gap: a
    name with a very short DNS lifetime can answer with a public address for the check
    and 127.0.0.1 for the connection ("DNS rebinding"). So Rosie connects to the address
    she checked, sends the real site name in the Host header, and gives it to TLS as the
    server name, so the certificate is still checked against the real site.
    """
    parsed = urlparse(url)
    host = parsed.hostname or ""
    literal = f"[{address}]" if ":" in address else address
    netloc = literal if parsed.port is None else f"{literal}:{parsed.port}"
    pinned = parsed._replace(netloc=netloc).geturl()
    return pinned, {"Host": parsed.netloc}, {"sni_hostname": host}


def proxy_in_use() -> bool:
    """Is a proxy set in the environment? Then the proxy looks names up, not Rosie."""
    names = {"http_proxy", "https_proxy", "all_proxy"}
    return any(key.lower() in names and value for key, value in os.environ.items())


_SKIP_TAGS = {"script", "style", "noscript", "svg", "template", "nav", "footer", "form", "iframe"}
_BLOCK_TAGS = {
    "p", "div", "br", "li", "ul", "ol", "tr", "table", "section", "article", "main",
    "header", "h1", "h2", "h3", "h4", "h5", "h6", "pre", "blockquote", "dd", "dt",
}  # fmt: skip


class _TextParser(HTMLParser):
    """HTML -> readable text: drops scripts, styles and menus; keeps paragraph breaks."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.parts: list[str] = []
        self.title = ""
        self._skip = 0
        self._in_title = False

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag in _SKIP_TAGS:
            self._skip += 1
        elif tag == "title":
            self._in_title = True
        elif tag in _BLOCK_TAGS:
            self.parts.append("\n")
        if tag in {"h1", "h2", "h3"} and not self._skip:
            self.parts.append("# ")

    def handle_startendtag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag in _BLOCK_TAGS:
            self.parts.append("\n")

    def handle_endtag(self, tag: str) -> None:
        if tag in _SKIP_TAGS:
            self._skip = max(0, self._skip - 1)
        elif tag == "title":
            self._in_title = False
        elif tag in _BLOCK_TAGS:
            self.parts.append("\n")

    def handle_data(self, data: str) -> None:
        if self._in_title:
            self.title += data
        elif not self._skip:
            self.parts.append(data)


def html_to_text(html: str) -> tuple[str, str]:
    """(title, text) of an HTML page."""
    parser = _TextParser()
    parser.feed(html)
    parser.close()
    lines = (" ".join(line.split()) for line in "".join(parser.parts).splitlines())
    text = "\n".join(line for line in lines if line and line != "#")
    return _clean(parser.title), text


_META_CHARSET = re.compile(rb"""<meta[^>]+charset\s*=\s*["']?\s*([\w.:-]+)""", re.IGNORECASE)


def decode_page(body: bytes, header_charset: str | None) -> str:
    """A page's text in its own encoding: the Content-Type charset, else a <meta charset>
    near the top, else UTF-8. Older Indian and Japanese sites still send windows-1252 or
    Shift_JIS, which read as UTF-8 would turn every non-ASCII letter into "?"."""
    charset = header_charset
    if not charset:
        meta = _META_CHARSET.search(body[:4096])
        charset = meta.group(1).decode("ascii") if meta else None
    try:
        return body.decode(charset or "utf-8", errors="replace")
    except LookupError:  # a charset Python doesn't know
        return body.decode("utf-8", errors="replace")


class PageReader:
    def __init__(
        self,
        http: httpx.Client,
        limiter: RateLimiter | None = None,
        resolve: Resolver = resolve_host,
        pin: bool = True,
    ) -> None:
        self.http = http  # must not follow redirects itself: each hop is checked here
        self.limiter = limiter or RateLimiter(10, 60.0)
        self.resolve = resolve
        self.pin = pin  # connect to the checked address (off only behind a proxy)

    def _fetch(self, url: str) -> tuple[str, str, str]:
        """(final url, content type, text) after checking every redirect hop."""
        for _ in range(MAX_REDIRECTS + 1):
            address = public_address(url, self.resolve)
            target, headers, extensions = url, {"User-Agent": USER_AGENT}, {}
            if self.pin:
                target, host, extensions = pinned_request(url, address)
                headers |= host
            try:
                with self.http.stream(
                    "GET", target, headers=headers, extensions=extensions
                ) as resp:
                    if resp.is_redirect and "location" in resp.headers:
                        url = urljoin(url, resp.headers["location"])
                        continue
                    if resp.status_code != 200:
                        raise ToolError(f"the site answered {resp.status_code}")
                    kind = resp.headers.get("content-type", "").split(";")[0].strip().lower()
                    if kind not in TEXT_TYPES:
                        raise ToolError(f"that link is not a web page ({kind or 'unknown type'})")
                    body = bytearray()
                    for chunk in resp.iter_bytes():
                        body.extend(chunk)
                        if len(body) > MAX_PAGE_BYTES:
                            break
                    page = bytes(body[:MAX_PAGE_BYTES])
                    return url, kind, decode_page(page, resp.charset_encoding)
            except httpx.HTTPError as exc:
                raise ToolError(f"couldn't load the page ({exc.__class__.__name__})") from exc
        raise ToolError(f"that link redirects more than {MAX_REDIRECTS} times")

    def read(self, url: str) -> str:
        check_public_url(url, self.resolve)  # refuse before spending the rate limit
        if not self.limiter.allow():
            wait = round(self.limiter.retry_after())
            raise ToolError(f"too many web requests this minute; try again in {wait} s")
        final, kind, raw = self._fetch(url.strip())
        if kind == "text/plain":
            title, text = "", raw.strip()
        else:
            title, text = html_to_text(raw)
        if not text:
            raise ToolError("that page has no readable text (it may need JavaScript)")
        if len(text) > MAX_PAGE_CHARS:
            text = text[:MAX_PAGE_CHARS] + "\n\n[... page truncated]"
        heading = f"# {title}\n" if title else ""
        return f"{heading}Source: {final}\n\n{text}"


def register_web_tools(
    registry: ToolRegistry, search: WebSearch, reader: PageReader | None = None
) -> None:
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

    if reader is None:
        return

    @registry.tool(
        "read_webpage",
        "Read one public web page as plain text, e.g. a link from web_search. "
        "Cite the link you read.",
        tier="read",
        action="web.search",
        link_arg="url",
        parameters={
            "type": "object",
            "properties": {"url": {"type": "string", "description": "An http(s) link"}},
            "required": ["url"],
        },
    )
    def _read_webpage(url: str) -> str:
        return reader.read(url)
