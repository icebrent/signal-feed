"""FastAPI entrypoint for Signal Feed."""

from __future__ import annotations

import json
import logging
import time
from datetime import datetime, timezone
from html import escape

from fastapi import FastAPI, HTTPException, Query, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import HTMLResponse, JSONResponse

from app.feeds import FeedAggregator, filter_and_deduplicate
from app.models import FeedResponse, SourceStats
from app.sources import SOURCES, SOURCE_BY_ID, Source

MIN_HOURS = 1
MAX_HOURS = 168


class JsonFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        payload: dict[str, object] = {
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "level": record.levelname,
            "event": record.getMessage(),
        }
        for field in ("method", "path", "status", "duration_ms", "source", "http_status", "item_count", "error"):
            if hasattr(record, field):
                payload[field] = getattr(record, field)
        return json.dumps(payload, ensure_ascii=False)


handler = logging.StreamHandler()
handler.setFormatter(JsonFormatter())
logging.basicConfig(level=logging.INFO, handlers=[handler], force=True)
# Structured route events replace raw request lines, which can contain secrets.
logging.getLogger("uvicorn.access").disabled = True
for name in ("httpx", "httpcore"):
    logging.getLogger(name).setLevel(logging.WARNING)
LOGGER = logging.getLogger("signal_feed")

app = FastAPI(title="Signal Feed", version="1.0.0")
aggregator = FeedAggregator()


@app.exception_handler(RequestValidationError)
async def invalid_request(request: Request, exc: RequestValidationError) -> JSONResponse:
    detail = [
        {"loc": error["loc"], "type": error["type"], "msg": "invalid request parameter"}
        for error in exc.errors()
    ]
    return JSONResponse(status_code=422, content={"detail": detail})


@app.middleware("http")
async def request_logging(request: Request, call_next):  # type: ignore[no-untyped-def]
    started = time.perf_counter()
    response = await call_next(request)
    LOGGER.info(
        "request",
        extra={
            "method": request.method,
            "path": getattr(request.scope.get("route"), "path", "<unmatched>"),
            "status": response.status_code,
            "duration_ms": round((time.perf_counter() - started) * 1000),
        },
    )
    return response


def parse_source_filter(source: str | None) -> list[Source]:
    if not source:
        return list(SOURCES)
    ids = [part.strip() for part in source.split(",") if part.strip()]
    if not ids:
        raise HTTPException(status_code=422, detail="source must contain at least one source_id")
    unknown = sorted(set(ids) - SOURCE_BY_ID.keys())
    if unknown:
        raise HTTPException(status_code=422, detail="unknown source_id")
    return [SOURCE_BY_ID[source_id] for source_id in dict.fromkeys(ids)]


async def build_feed(hours: int, source: str | None, *, now: datetime | None = None) -> FeedResponse:
    generated_at = now or datetime.now(timezone.utc)
    selected = parse_source_filter(source)
    batch = await aggregator.collect(selected)
    items = filter_and_deduplicate(batch.items, now=generated_at, hours=hours)
    return FeedResponse(
        generated_at=generated_at,
        window_hours=hours,
        count=len(items),
        sources=SourceStats(
            success=len(selected) - len(batch.failures),
            failed=len(batch.failures),
            failures=batch.failures,
        ),
        items=items,
    )


@app.get("/api/feed", response_model=FeedResponse)
async def api_feed(
    hours: int = Query(24, ge=MIN_HOURS, le=MAX_HOURS),
    source: str | None = Query(None),
) -> FeedResponse:
    return await build_feed(hours, source)


@app.get("/api/sources")
async def api_sources() -> dict[str, object]:
    return {
        "count": len(SOURCES),
        "sources": [
            {"source_id": source.source_id, "name": source.name, "feed_url": source.feed_url, "status": "configured"}
            for source in SOURCES
        ],
    }


@app.get("/health")
async def health() -> dict[str, str]:
    return {"status": "ok"}


@app.get("/", response_class=HTMLResponse)
async def index(
    hours: int = Query(24, ge=MIN_HOURS, le=MAX_HOURS),
    source: str | None = Query(None),
) -> str:
    feed = await build_feed(hours, source)
    articles: list[str] = []
    for item in feed.items:
        title = escape(item.title or "Untitled")
        link = f'<a href="{escape(item.url, quote=True)}" rel="noreferrer noopener">{title}</a>' if item.url else title
        published = item.published_at.isoformat() if item.published_at else "Unknown"
        summary = f"<p>{escape(item.summary)}</p>" if item.summary else ""
        articles.append(
            f'<article><p class="source">{escape(item.source_name)}</p><h2>{link}</h2>'
            f'<p><time datetime="{escape(published)}">{escape(published)}</time></p>{summary}</article>'
        )
    failures = ""
    if feed.sources.failures:
        names = ", ".join(escape(failure.name) for failure in feed.sources.failures)
        failures = f'<p class="notice">Unavailable sources: {names}</p>'
    return f"""<!doctype html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>Signal Feed</title><style>
body{{font-family:system-ui,sans-serif;max-width:52rem;margin:2rem auto;padding:0 1rem;line-height:1.5;color:#202124}}
header{{border-bottom:1px solid #ddd;margin-bottom:2rem}}article{{border-bottom:1px solid #ddd;padding:0 0 1.25rem;margin:0 0 1.5rem}}
h1{{margin-bottom:.25rem}}h2{{font-size:1.15rem;margin:.25rem 0}}.source{{font-weight:700;margin-bottom:0}}.notice{{color:#8a3b12}}
</style></head><body><header><h1>Signal Feed</h1>
<p>Request time: <time datetime="{feed.generated_at.isoformat()}">{feed.generated_at.isoformat()}</time><br>
Window: last {feed.window_hours} hours<br>Article count: {feed.count}<br>
Sources: {feed.sources.success} available, {feed.sources.failed} unavailable</p>{failures}</header>
<main>{''.join(articles) or '<p>No articles found in this window.</p>'}</main></body></html>"""
