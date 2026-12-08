"""web_search: DuckDuckGo's HTML results parsed offline, with a fake HTTP transport."""

from __future__ import annotations

import httpx
import pytest

from rosie.__main__ import build_registry
from rosie.config import RosieConfig, WebConfig
from rosie.ratelimit import RateLimiter
from rosie.safety import PermissionPolicy, SafetyGate
from rosie.tools import ToolError, ToolRegistry
from rosie.web import (
    SEARCH_URL,
    PageReader,
    WebSearch,
    check_public_url,
    decode_page,
    format_results,
    html_to_text,
    parse_results,
    pinned_request,
    proxy_in_use,
    register_web_tools,
)

# Shaped like html.duckduckgo.com/html/ output: an ad, two results, one duplicate.
PAGE = """
<div class="result results_links result--ad">
  <a class="result__a" href="//duckduckgo.com/y.js?ad_provider=x&u3=spam">Buy DBMS notes</a>
  <a class="result__snippet" href="#">Sponsored</a>
</div>
<div class="result results_links">
  <h2 class="result__title">
    <a rel="nofollow" class="result__a"
       href="//duckduckgo.com/l/?uddg=https%3A%2F%2Fen.wikipedia.org%2Fwiki%2FThird_normal_form&amp;rut=abc">
       Third normal <b>form</b> - Wikipedia</a>
  </h2>
  <a class="result__snippet" href="#">Third normal form (<b>3NF</b>) is a database
     schema design approach &amp; more.</a>
</div>
<div class="result results_links">
  <a rel="nofollow" class="result__a" href="https://www.geeksforgeeks.org/3nf/">3NF in DBMS</a>
  <a class="result__snippet" href="#">A relation is in 3NF if ...</a>
</div>
<div class="result results_links">
  <a class="result__a" href="https://www.geeksforgeeks.org/3nf/">3NF in DBMS (again)</a>
</div>
"""


def fake_http(status: int = 200, body: str = PAGE, seen: list | None = None) -> httpx.Client:
    def handler(request: httpx.Request) -> httpx.Response:
        if seen is not None:
            seen.append(request)
        return httpx.Response(status, text=body)

    return httpx.Client(transport=httpx.MockTransport(handler))


def test_parse_unwraps_links_drops_ads_and_duplicates() -> None:
    results = parse_results(PAGE)
    assert [r.url for r in results] == [
        "https://en.wikipedia.org/wiki/Third_normal_form",
        "https://www.geeksforgeeks.org/3nf/",
    ]
    assert results[0].title == "Third normal form - Wikipedia"
    assert (
        results[0].snippet == "Third normal form (3NF) is a database schema design approach & more."
    )


def test_parse_respects_limit_and_cuts_long_snippets() -> None:
    row = '<a class="result__a" href="https://e.com/{n}">R{n}</a>'
    row += '<a class="result__snippet">' + "x" * 500 + "</a>"
    results = parse_results("".join(row.format(n=n) for n in range(10)), limit=3)
    assert len(results) == 3
    assert len(results[0].snippet) == 300 and results[0].snippet.endswith("...")


def test_parse_of_a_page_without_results_is_empty() -> None:
    assert parse_results("<html><body>No results.</body></html>") == []


def test_search_posts_query_without_any_key() -> None:
    seen: list[httpx.Request] = []
    results = WebSearch(fake_http(seen=seen)).search("  3NF example ", max_results=1)
    assert len(results) == 1
    request = seen[0]
    assert str(request.url) == SEARCH_URL and request.method == "POST"
    assert b"q=3NF+example" in request.content
    assert "authorization" not in request.headers


@pytest.mark.parametrize("query", ["", "   ", "x" * 301])
def test_search_rejects_empty_or_huge_queries(query: str) -> None:
    with pytest.raises(ToolError):
        WebSearch(fake_http()).search(query)


def test_search_reports_refusal_and_network_errors() -> None:
    with pytest.raises(ToolError, match="refused the search \\(202\\)"):
        WebSearch(fake_http(202, "challenge")).search("q")

    def boom(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("offline")

    offline = httpx.Client(transport=httpx.MockTransport(boom))
    with pytest.raises(ToolError, match="couldn't reach"):
        WebSearch(offline).search("q")


def test_search_is_rate_limited() -> None:
    clock = [0.0]
    search = WebSearch(fake_http(), RateLimiter(2, 60.0, clock=lambda: clock[0]))
    search.search("a")
    search.search("b")
    with pytest.raises(ToolError, match="too many searches"):
        search.search("c")
    clock[0] = 61.0
    assert search.search("d")


def test_format_results() -> None:
    assert format_results("zzz", []) == "No web results for 'zzz'."
    text = format_results("3NF", parse_results(PAGE))
    assert text.startswith("Web results for '3NF':\n1. Third normal form - Wikipedia")
    assert "\n2. 3NF in DBMS\n   https://www.geeksforgeeks.org/3nf/" in text


def test_tool_is_allowed_by_the_users_policy() -> None:
    registry = ToolRegistry()
    register_web_tools(registry, WebSearch(fake_http()))
    tool = registry.get("web_search")
    assert tool.action == "web.search"
    gate = SafetyGate(PermissionPolicy.load())  # nobody to ask: only "allow" passes
    assert gate.check(tool, {"query": "x"}).allowed
    assert "Wikipedia" in registry.call("web_search", {"query": "3NF", "max_results": 2})


def test_registry_has_web_search_unless_disabled(tmp_path) -> None:
    assert "web_search" in build_registry(RosieConfig(data_dir=tmp_path)).names()
    off = RosieConfig(data_dir=tmp_path, web=WebConfig(enabled=False))
    assert "web_search" not in build_registry(off).names()


# ---- read_webpage -----------------------------------------------------------------

ARTICLE = """<html><head><title>Third normal form - Wikipedia</title>
<style>body {color: red}</style><script>track()</script></head>
<body><nav>Main menu Home About</nav>
<h1>Third normal form</h1>
<p>Third normal form (3NF) is a database schema design approach.</p>
<p>It was defined in 1971 by <a href="/wiki/Codd">Edgar F. Codd</a>.<br>Second line.</p>
<footer>Privacy policy</footer></body></html>"""


def public(host: str) -> list[str]:
    return {"en.wikipedia.org": ["208.80.154.224"], "router.home": ["192.168.1.1"]}.get(
        host, ["93.184.216.34"]
    )


def asked_for(request: httpx.Request) -> str:
    """The link Rosie meant: the request goes to an address, the site is in Host."""
    return str(request.url.copy_with(netloc=request.headers["host"].encode()))


def site(routes: dict[str, httpx.Response], seen: list | None = None) -> httpx.Client:
    def handler(request: httpx.Request) -> httpx.Response:
        if seen is not None:
            seen.append(asked_for(request))
        return routes.get(asked_for(request), httpx.Response(404))

    return httpx.Client(transport=httpx.MockTransport(handler))


def html(body: str = ARTICLE) -> httpx.Response:
    return httpx.Response(200, text=body, headers={"content-type": "text/html; charset=utf-8"})


WIKI = "https://en.wikipedia.org/wiki/3NF"


def test_html_to_text_keeps_content_and_drops_chrome() -> None:
    title, text = html_to_text(ARTICLE)
    assert title == "Third normal form - Wikipedia"
    assert text.splitlines() == [
        "# Third normal form",
        "Third normal form (3NF) is a database schema design approach.",
        "It was defined in 1971 by Edgar F. Codd.",
        "Second line.",
    ]
    for junk in ("track()", "color: red", "Main menu", "Privacy policy"):
        assert junk not in text


def test_read_returns_title_source_and_text() -> None:
    reader = PageReader(site({WIKI: html()}), resolve=public)
    page = reader.read(WIKI)
    assert page.startswith("# Third normal form - Wikipedia\nSource: " + WIKI + "\n\n")
    assert "defined in 1971" in page


@pytest.mark.parametrize(
    "url",
    [
        "file:///C:/Users/renis/secrets.txt",
        "ftp://example.com/x",
        "http://localhost:11434/api/tags",  # Ollama on this PC
        "http://127.0.0.1:8765/",  # the orb bridge
        "http://[::1]/",
        "http://[::ffff:127.0.0.1]/",
        "http://192.168.1.1/admin",  # the router
        "http://10.0.0.5/",
        "http://169.254.169.254/latest/meta-data/",
        "http://router.home/",  # a name that resolves to the home network
        "https://user:pass@example.com/",
        "https:///nohost",
    ],
)
def test_private_or_odd_links_are_refused(url: str) -> None:
    def resolve(host: str) -> list[str]:
        return ["127.0.0.1"] if host == "localhost" else public(host)

    with pytest.raises(ToolError):
        check_public_url(url, resolve)


def test_every_redirect_hop_is_checked() -> None:
    seen: list[str] = []
    routes = {
        WIKI: httpx.Response(302, headers={"location": "/wiki/Moved"}),
        "https://en.wikipedia.org/wiki/Moved": httpx.Response(
            301, headers={"location": "http://192.168.1.1/admin"}
        ),
    }
    reader = PageReader(site(routes, seen), resolve=public)
    with pytest.raises(ToolError, match="private or local"):
        reader.read(WIKI)
    assert seen == [WIKI, "https://en.wikipedia.org/wiki/Moved"]  # router never asked


def test_a_good_redirect_is_followed_and_reported() -> None:
    routes = {
        WIKI: httpx.Response(301, headers={"location": "https://en.wikipedia.org/wiki/New"}),
        "https://en.wikipedia.org/wiki/New": html(),
    }
    page = PageReader(site(routes), resolve=public).read(WIKI)
    assert "Source: https://en.wikipedia.org/wiki/New" in page


def test_redirect_loops_stop() -> None:
    loop = {WIKI: httpx.Response(302, headers={"location": WIKI})}
    with pytest.raises(ToolError, match="redirects more than 5"):
        PageReader(site(loop), resolve=public).read(WIKI)


def test_non_pages_errors_and_empty_pages() -> None:
    pdf = httpx.Response(200, content=b"%PDF", headers={"content-type": "application/pdf"})
    reader = PageReader(site({WIKI: pdf}), resolve=public)
    with pytest.raises(ToolError, match="not a web page \\(application/pdf\\)"):
        reader.read(WIKI)
    with pytest.raises(ToolError, match="answered 404"):
        PageReader(site({}), resolve=public).read(WIKI)
    empty = html("<html><body><script>app()</script></body></html>")
    with pytest.raises(ToolError, match="needs? JavaScript|no readable text"):
        PageReader(site({WIKI: empty}), resolve=public).read(WIKI)


def test_plain_text_and_size_caps() -> None:
    txt = httpx.Response(200, text="hello\n" * 5000, headers={"content-type": "text/plain"})
    page = PageReader(site({WIKI: txt}), resolve=public).read(WIKI)
    assert page.startswith("Source: ")
    assert page.endswith("[... page truncated]")
    assert len(page) < 12_200

    huge = html("<p>" + "a" * 3_000_000 + "</p>")
    assert PageReader(site({WIKI: huge}), resolve=public).read(WIKI).endswith("truncated]")


def test_refused_links_do_not_use_up_the_rate_limit() -> None:
    clock = [0.0]
    limiter = RateLimiter(1, 60.0, clock=lambda: clock[0])
    reader = PageReader(site({WIKI: html()}), limiter, resolve=public)
    with pytest.raises(ToolError):
        reader.read("http://127.0.0.1/")
    assert reader.read(WIKI)
    with pytest.raises(ToolError, match="too many web requests"):
        reader.read(WIKI)


def test_read_webpage_tool_registered_with_web_search(tmp_path) -> None:
    registry = build_registry(RosieConfig(data_dir=tmp_path))
    tool = registry.get("read_webpage")
    assert tool.action == "web.search" and tool.tier == "read"


def test_rosie_connects_to_the_address_she_checked() -> None:
    # DNS rebinding: the name answers a public address for the check, 127.0.0.1 later.
    # Rosie never looks it up twice: she connects to the checked address.
    sent: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        sent.append(request)
        return html()

    lookups: list[str] = []

    def rebinding(host: str) -> list[str]:  # public for Rosie's checks, local after that
        lookups.append(host)
        return ["93.184.216.34"] if len(lookups) <= 2 else ["127.0.0.1"]

    reader = PageReader(httpx.Client(transport=httpx.MockTransport(handler)), resolve=rebinding)
    page = reader.read("https://rebind.example:8443/wiki?x=1")
    assert "Source: https://rebind.example:8443/wiki?x=1" in page
    (request,) = sent
    assert str(request.url) == "https://93.184.216.34:8443/wiki?x=1"
    assert request.headers["host"] == "rebind.example:8443"
    assert request.extensions["sni_hostname"] == "rebind.example"  # certificate check
    assert len(lookups) == 2  # nothing looked the name up again to connect


def test_pinned_request_handles_ipv6_and_default_ports() -> None:
    url, headers, ext = pinned_request("https://example.com/a", "2606:2800:220:1::1")
    assert url == "https://[2606:2800:220:1::1]/a"
    assert headers == {"Host": "example.com"} and ext == {"sni_hostname": "example.com"}


def test_a_name_with_no_addresses_is_refused() -> None:
    with pytest.raises(ToolError, match="couldn't find"):
        check_public_url("https://nothing.example/", lambda host: [])


def test_proxy_in_use_reads_the_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    for name in ("HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY", "http_proxy", "https_proxy"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.delenv("all_proxy", raising=False)
    assert not proxy_in_use()
    monkeypatch.setenv("HTTPS_PROXY", "http://10.0.0.1:3128")
    assert proxy_in_use()


def test_pages_are_read_in_their_own_charset() -> None:
    latin = "<p>Café menu: crème brûlée</p>".encode("windows-1252")
    in_header = httpx.Response(
        200, content=latin, headers={"content-type": "text/html; charset=windows-1252"}
    )
    assert "crème brûlée" in PageReader(site({WIKI: in_header}), resolve=public).read(WIKI)
    meta = (
        b'<html><head><meta charset="shift_jis"></head><body><p>'
        + "東京".encode("shift_jis")
        + b"</p>"
    )
    in_meta = httpx.Response(200, content=meta, headers={"content-type": "text/html"})
    assert "東京" in PageReader(site({WIKI: in_meta}), resolve=public).read(WIKI)


def test_decode_page_falls_back_to_utf8() -> None:
    assert decode_page("₹ 500".encode(), None) == "₹ 500"
    assert decode_page("₹ 500".encode(), "no-such-charset") == "₹ 500"
