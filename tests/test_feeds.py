from datetime import datetime, timedelta, timezone

import feedparser
import httpx
import pytest

from app.feeds import FeedAggregator, filter_and_deduplicate, normalize_entry
from app.models import FeedItem
from app.sources import Source


NOW = datetime(2026, 9, 4, 9, 0, tzinfo=timezone.utc)
SOURCE = Source("test", "Test Source", "https://example.com/feed.xml")


def item(*, url: str | None, published_at: datetime, title: str = "Title", source_id: str = "test") -> FeedItem:
    return FeedItem(
        id="id",
        source_id=source_id,
        source_name="Test",
        title=title,
        url=url,
        published_at=published_at,
        summary=None,
        author=None,
        fetched_at=NOW,
    )


def test_rolling_24_hour_filter_includes_boundary_and_excludes_older() -> None:
    items = [
        item(url="https://example.com/new", published_at=NOW - timedelta(hours=1)),
        item(url="https://example.com/boundary", published_at=NOW - timedelta(hours=24)),
        item(url="https://example.com/old", published_at=NOW - timedelta(hours=24, seconds=1)),
    ]
    result = filter_and_deduplicate(items, now=NOW, hours=24)
    assert [entry.url for entry in result] == ["https://example.com/new", "https://example.com/boundary"]


def test_timezone_handling_uses_same_instant() -> None:
    jst = timezone(timedelta(hours=9))
    request_time = datetime(2026, 9, 4, 18, 0, tzinfo=jst)
    published = datetime(2026, 9, 3, 18, 0, tzinfo=jst)
    assert filter_and_deduplicate([item(url="https://example.com/a", published_at=published)], now=request_time, hours=24)


def test_normalization_strips_markup_and_normalizes_utc() -> None:
    parsed = feedparser.parse(
        b"""<rss version="2.0"><channel><item><title>Hello &amp; world</title>
        <link>https://EXAMPLE.com:443/a#fragment</link><description><![CDATA[<p>Useful <b>summary</b></p>]]></description>
        <author>Alice</author><pubDate>Fri, 04 Sep 2026 09:00:00 +0900</pubDate></item></channel></rss>"""
    )
    normalized = normalize_entry(parsed.entries[0], SOURCE, NOW)
    assert normalized.title == "Hello & world"
    assert normalized.url == "https://example.com/a"
    assert normalized.summary == "Useful summary"
    assert normalized.published_at == datetime(2026, 9, 4, 0, 0, tzinfo=timezone.utc)


def test_url_deduplication_ignores_fragment() -> None:
    result = filter_and_deduplicate(
        [
            item(url="https://example.com/a#one", published_at=NOW),
            item(url="https://example.com/a#two", published_at=NOW - timedelta(minutes=1)),
        ],
        now=NOW,
        hours=24,
    )
    assert len(result) == 1


@pytest.mark.asyncio
async def test_one_failed_source_does_not_break_others(monkeypatch: pytest.MonkeyPatch) -> None:
    good = Source("good", "Good", "https://good.example/feed")
    bad = Source("bad", "Bad", "https://bad.example/feed")

    async def handler(request: httpx.Request) -> httpx.Response:
        if request.url.host == "bad.example":
            return httpx.Response(500, request=request)
        return httpx.Response(
            200,
            request=request,
            content=b"<rss version='2.0'><channel><item><title>OK</title><link>https://example.com/ok</link><pubDate>Fri, 04 Sep 2026 09:00:00 GMT</pubDate></item></channel></rss>",
        )

    original_client = httpx.AsyncClient

    def mocked_client(*args, **kwargs):  # type: ignore[no-untyped-def]
        kwargs["transport"] = httpx.MockTransport(handler)
        return original_client(*args, **kwargs)

    monkeypatch.setattr(httpx, "AsyncClient", mocked_client)
    batch = await FeedAggregator(cache_ttl_seconds=60).collect([good, bad])
    assert len(batch.items) == 1
    assert [failure.source_id for failure in batch.failures] == ["bad"]


@pytest.mark.asyncio
async def test_source_deadline_does_not_block_other_sources(monkeypatch: pytest.MonkeyPatch) -> None:
    fast = Source("fast", "Fast", "https://fast.example/feed")
    slow = Source("slow", "Slow", "https://slow.example/feed")

    async def fake_fetch(_client: httpx.AsyncClient, source: Source) -> list[FeedItem]:
        if source.source_id == "slow":
            import asyncio

            await asyncio.sleep(1)
        return [item(url=f"https://example.com/{source.source_id}", published_at=NOW, source_id=source.source_id)]

    monkeypatch.setattr("app.feeds.fetch_source", fake_fetch)
    monkeypatch.setattr("app.feeds.FETCH_TIMEOUT_SECONDS", 0.01)
    batch = await FeedAggregator(cache_ttl_seconds=0).collect([fast, slow])
    assert [entry.source_id for entry in batch.items] == ["fast"]
    assert [failure.source_id for failure in batch.failures] == ["slow"]
    assert batch.failures[0].error == "source deadline exceeded"
