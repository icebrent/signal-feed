"""Offline checks for the public feed boundary."""

import asyncio
import logging

import httpx
import pytest
from fastapi.testclient import TestClient

from app.feeds import FeedError, canonicalize_url, fetch_source
from app.main import JsonFormatter, app
from app.sources import SOURCES, Source

SOURCE = Source("test", "Test", "https://news.example/feed")
RSS = b"""<rss version="2.0"><channel><title>Test</title><item>
<title>Story</title><link>https://news.example/story?p=3&amp;token=MARKER</link>
</item></channel></rss>"""


def fetch(handler):
    async def run():
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler), follow_redirects=True) as client:
            return await fetch_source(client, SOURCE)

    return asyncio.run(run())


@pytest.mark.parametrize("url", [
    "http://news.example/feed", "https://user@news.example/", "https://news.example:444/",
    "https://news.example/?token=MARKER", "https://news.example/#MARKER", "https:///feed",
])
def test_reject_private_or_invalid_config(url):
    with pytest.raises(ValueError) as error:
        Source("test", "Test", url)
    assert "MARKER" not in str(error.value)


@pytest.mark.parametrize("location", [
    "http://news.example/new", "//other.example/feed", "https://news.example:444/",
    "https://user@news.example/feed", "/feed?key=MARKER", "/feed#MARKER",
])
def test_redirect_rejected_before_request(location, caplog):
    requests = []

    def handler(request):
        requests.append(str(request.url))
        return httpx.Response(302, headers={"Location": location})

    with pytest.raises(FeedError) as error:
        fetch(handler)
    assert requests == [SOURCE.feed_url]
    assert "MARKER" not in str(error.value) + caplog.text


def test_redirect_limit():
    requests = []

    def handler(request):
        requests.append(request)
        return httpx.Response(307, headers={"Location": "/loop"})

    with pytest.raises(FeedError, match="too many redirects"):
        fetch(handler)
    assert len(requests) == 4


def test_relative_and_absolute_redirects():
    def handler(request):
        if request.url.path == "/feed":
            return httpx.Response(308, headers={"Location": "new"})
        if request.url.path == "/new":
            return httpx.Response(301, headers={"Location": "https://news.example/final"})
        return httpx.Response(200, content=RSS)

    assert fetch(handler)[0].url == "https://news.example/story?p=3"


@pytest.mark.parametrize("url", [
    "javascript:void(0)", "data:text/html,invalid", "//news.example", "/local",
    "https://@news.example", "https://news.example:bad/", "https://bad host/",
    "https://news.example\\other", "https://news.example/\nnext",
])
def test_invalid_article_link(url):
    assert canonicalize_url(url) is None


def test_article_query():
    url = "https://News.example:443/?id=42&access_%74oken=MARKER&X-Amz-Signature=MARKER&q=a%2Fb#MARKER"
    assert canonicalize_url(url) == "https://news.example/?id=42&q=a%2Fb"


def test_public_api_and_logs(caplog):
    caplog.set_level(logging.INFO)
    with TestClient(app) as client:
        sources = client.get("/api/sources").json()["sources"]
        assert len(sources) == len(SOURCES) == 10
        assert all(s["feed_url"].startswith("https://") for s in sources)
        for name in ("source", "hours"):
            response = client.get("/api/feed", params={name: "MARKER"})
            assert response.status_code == 422
            assert "MARKER" not in response.text
        assert client.get("/MARKER").status_code == 404
    events = [JsonFormatter().format(r) for r in caplog.records]
    assert any("/api/feed" in e for e in events)
    assert all("MARKER" not in e for e in events)
    assert logging.getLogger("uvicorn.access").disabled


def test_redirect_preserves_size_limit(monkeypatch):
    monkeypatch.setattr("app.feeds.MAX_FEED_BYTES", 16)

    def handler(request):
        if request.url.path == "/feed":
            return httpx.Response(302, headers={"Location": "/large"})
        return httpx.Response(200, content=RSS)

    with pytest.raises(FeedError, match="exceeds 16 bytes"):
        fetch(handler)
