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
    WebSearch,
    format_results,
    parse_results,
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
