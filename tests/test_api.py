from datetime import datetime, timedelta, timezone

from fastapi.testclient import TestClient

from app.feeds import FetchBatch
from app.main import aggregator, app, parse_source_filter
from app.models import FeedItem


client = TestClient(app)


def test_health_and_sources_do_not_fetch(monkeypatch) -> None:  # type: ignore[no-untyped-def]
    async def should_not_run(*args, **kwargs):  # type: ignore[no-untyped-def]
        raise AssertionError("sources endpoint must not fetch feeds")

    monkeypatch.setattr(aggregator, "collect", should_not_run)
    assert client.get("/health").json() == {"status": "ok"}
    response = client.get("/api/sources")
    assert response.status_code == 200
    assert response.json()["count"] == 10


def test_hours_validation() -> None:
    assert client.get("/api/feed?hours=0").status_code == 422
    assert client.get("/api/feed?hours=169").status_code == 422


def test_source_filter_supports_one_or_many() -> None:
    assert [source.source_id for source in parse_source_filter("insideevs,eetimes-japan")] == ["insideevs", "eetimes-japan"]
    assert client.get("/api/feed?source=unknown").status_code == 422


def test_api_basic_response_and_html(monkeypatch) -> None:  # type: ignore[no-untyped-def]
    async def collect(_sources):  # type: ignore[no-untyped-def]
        return FetchBatch(
            items=[
                FeedItem(
                    id="abc",
                    source_id="insideevs",
                    source_name="InsideEVs",
                    title="An article",
                    url="https://example.com/article",
                    published_at=datetime.now(timezone.utc) - timedelta(minutes=1),
                    summary="Summary",
                    author=None,
                    fetched_at=datetime.now(timezone.utc),
                )
            ],
            failures=[],
        )

    monkeypatch.setattr(aggregator, "collect", collect)
    response = client.get("/api/feed?hours=24&source=insideevs")
    assert response.status_code == 200
    body = response.json()
    assert body["window_hours"] == 24
    assert body["count"] == 1
    assert body["sources"] == {"success": 1, "failed": 0, "failures": []}
    page = client.get("/?source=insideevs")
    assert page.status_code == 200
    assert "<article>" in page.text
    assert "An article" in page.text
