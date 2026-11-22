import json

import pytest

from tmi.errors import ApprovalRequired, ProviderModeError
from tmi.http_client import HttpResponse
from tmi.paths import project_root
from tmi.studio import Studio
from tmi.tools import web_research
from tmi.tools.web_research import FetchBlocked, WebResearch, check_url, html_to_text

PUBLIC = lambda host: ["93.184.216.34"]  # noqa: E731

PAGE = b"<html><head><title>Moon Facts</title><script>evil()</script></head><body><p>The Moon is 384,400 km away.</p></body></html>"


def studio(tmp_path, mode="live"):
    return Studio.open(project_root(), data_path=tmp_path / "data", env_file=tmp_path / "missing.env",
                       environ={"TMI_PROVIDER_MODE": mode, "TMI_BUDGET_USD": "25",
                                "OPENAI_API_KEY": "sk-testsecret1234", "TAVILY_API_KEY": "tvly-test123456",
                                "SERPER_API_KEY": "serper-test123456"}, use_process_env=False)


def grant(desk, provider, operation):
    row = desk.gate.request_spend(provider=provider, operation=operation, amount_usd=1.0, note="t")
    desk.gate.grant(row["id"])
    return row["id"]


@pytest.mark.parametrize("url", [
    "http://127.0.0.1/", "http://localhost:8000/", "http://10.0.0.5/", "http://192.168.1.1/",
    "http://169.254.169.254/latest/meta-data/", "http://[::1]/", "http://0.0.0.0/", "http://172.16.0.1/",
    "file:///etc/passwd", "ftp://example.com/", "gopher://x/", "http://user:pw@example.com/",
    "http://[::ffff:127.0.0.1]/", "http://foo.localhost/",
])
def test_ssrf_blocked(url):
    with pytest.raises(FetchBlocked):
        check_url(url, PUBLIC)


def test_dns_to_private_blocked_and_no_fetch():
    fetched = []
    wr = WebResearch(fetch=lambda *a: fetched.append(a), resolver=lambda h: ["10.1.2.3"])
    with pytest.raises(FetchBlocked):
        wr.fetch_page("http://internal.example.com/")
    assert fetched == []


def test_redirect_to_private_blocked():
    seen = []

    def fetch(method, url, headers, body, timeout, max_bytes):
        seen.append(url)
        return HttpResponse(302, {"location": "http://127.0.0.1/admin"}, b"")

    wr = WebResearch(fetch=fetch, resolver=PUBLIC)
    with pytest.raises(FetchBlocked):
        wr.fetch_page("http://example.com/")
    assert seen == ["http://example.com/"]


def test_fetch_strips_html_and_caps_size():
    def fetch(method, url, headers, body, timeout, max_bytes):
        assert timeout <= 60
        return HttpResponse(200, {"content-type": "text/html; charset=utf-8"}, PAGE + b"x" * (max_bytes + 10))

    page = WebResearch(fetch=fetch, resolver=PUBLIC).fetch_page("https://example.com/moon", max_bytes=2048)
    assert page["title"] == "Moon Facts"
    assert "384,400" in page["text"] and "evil" not in page["text"] and "<p>" not in page["text"]
    assert page["truncated"] is True


def test_binary_rejected():
    fetch = lambda *a: HttpResponse(200, {"content-type": "application/octet-stream"}, b"\x00\x01")  # noqa: E731
    with pytest.raises(FetchBlocked):
        WebResearch(fetch=fetch, resolver=PUBLIC).fetch_page("https://example.com/a.bin")


def test_html_to_text():
    title, text = html_to_text("<title>T &amp; U</title><style>.a{}</style><div>A&nbsp;B</div><!-- c -->")
    assert title == "T & U" and "A\xa0B" in text and ".a" not in text


def test_search_without_approval_sends_nothing(tmp_path):
    desk = studio(tmp_path)
    calls = []
    wr = WebResearch(settings=desk.settings, gate=desk.gate, transport=lambda *a: calls.append(a))
    with pytest.raises(ApprovalRequired):
        wr.search("moon distance", approval_id="")
    with pytest.raises(ApprovalRequired):
        wr.answer("moon distance", search_approval_id="", llm_approval_id="")
    pending = desk.gate.request_spend(provider="tavily", operation="search", amount_usd=1.0, note="t")
    with pytest.raises(ApprovalRequired):
        wr.search("moon distance", approval_id=pending["id"])
    assert calls == []
    mock = studio(tmp_path / "m", mode="mock")
    wr2 = WebResearch(settings=mock.settings, gate=mock.gate, transport=lambda *a: calls.append(a))
    with pytest.raises(ProviderModeError):
        wr2.search("moon", approval_id="x")
    assert calls == []


def test_serper_search_shape(tmp_path):
    desk = studio(tmp_path)

    def transport(method, url, headers, body, timeout):
        assert "serper" in url
        return HttpResponse(200, {}, json.dumps({"organic": [{"title": "A", "link": "https://a.com", "snippet": "s"}]}).encode())

    wr = WebResearch(settings=desk.settings, gate=desk.gate, transport=transport, search_provider="serper")
    assert wr.search("q", grant(desk, "serper", "search")) == [{"title": "A", "url": "https://a.com", "snippet": "s"}]


def test_answer_includes_citations(tmp_path):
    desk = studio(tmp_path)
    prompts = []

    def transport(method, url, headers, body, timeout):
        if "tavily" in url:
            return HttpResponse(200, {}, json.dumps({"results": [
                {"title": "Moon", "url": "https://example.com/moon", "content": "snip"},
                {"title": "NASA", "url": "https://nasa.example.org/moon", "content": "nasa snip"},
            ]}).encode())
        prompts.append(json.loads(body)["messages"][0]["content"])
        payload = {"choices": [{"message": {"content": "The Moon is about 384,400 km away [1][2]."}}]}
        return HttpResponse(200, {}, json.dumps(payload).encode())

    def fetch(method, url, headers, body, timeout, max_bytes):
        if "nasa" in url:
            raise OSError("boom")  # falls back to the search snippet
        return HttpResponse(200, {"content-type": "text/html"}, PAGE)

    wr = WebResearch(settings=desk.settings, gate=desk.gate, transport=transport, fetch=fetch, resolver=PUBLIC)
    out = wr.answer("How far is the Moon?", grant(desk, "tavily", "search"), grant(desk, "openai", "web_answer"))
    assert "[1] https://example.com/moon" in out["answer"]
    assert "[2] https://nasa.example.org/moon" in out["answer"]
    assert [s["n"] for s in out["sources"]] == [1, 2]
    assert "[1] Moon <https://example.com/moon>" in prompts[0] and "384,400" in prompts[0]
    assert "nasa snip" in prompts[0]


def test_tools_registry():
    names = {t["name"] for t in web_research.TOOLS}
    assert names == {"web_search", "web_fetch_page", "web_answer"}
    for tool in web_research.TOOLS:
        assert tool["parameters"]["type"] == "object" and callable(tool["handler"])
    fetch = {t["name"]: t["handler"] for t in web_research.TOOLS}["web_fetch_page"]
    with pytest.raises(FetchBlocked):
        fetch(url="http://127.0.0.1/")
