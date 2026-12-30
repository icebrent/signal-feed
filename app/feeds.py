"""Feed fetching, parsing, normalization, filtering, and deduplication."""

from __future__ import annotations

import asyncio
import calendar
import hashlib
import html
import io
import logging
import re
import time
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from html.parser import HTMLParser
from typing import Iterable, NoReturn
from urllib.parse import unquote_plus, urljoin, urlsplit, urlunsplit

import feedparser
import httpx

from app.models import FeedItem, SourceFailure
from app.sources import Source, feed_host, valid_host

LOGGER = logging.getLogger("signal_feed.feeds")
USER_AGENT = "SignalFeed/1.0 (+https://github.com/signal-feed)"
FETCH_TIMEOUT_SECONDS = 15.0
MAX_REDIRECTS = 3
MAX_FEED_BYTES = 5 * 1024 * 1024
CACHE_TTL_SECONDS = 5 * 60


class FeedError(Exception):
    """A safe, externally reportable feed failure."""


class _TextExtractor(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.parts: list[str] = []

    def handle_data(self, data: str) -> None:
        self.parts.append(data)


def clean_text(value: object, *, max_length: int = 2000) -> str | None:
    if value is None:
        return None
    parser = _TextExtractor()
    try:
        parser.feed(str(value))
        text = " ".join(parser.parts)
    except Exception:
        text = re.sub(r"<[^>]+>", " ", str(value))
    text = re.sub(r"\s+", " ", html.unescape(text)).strip()
    if not text:
        return None
    return text[:max_length]


def _entry_datetime(entry: feedparser.FeedParserDict) -> datetime | None:
    for key in ("published_parsed", "updated_parsed", "created_parsed"):
        parsed = entry.get(key)
        if parsed:
            try:
                return datetime.fromtimestamp(calendar.timegm(parsed), tz=timezone.utc)
            except (OverflowError, TypeError, ValueError):
                continue
    return None


_PRIVATE_PARAM = re.compile(
    r"(?:^|[-_.])(?:token|key|apikey|accesstoken|signature|sig|auth|authorization|"
    r"password|passwd|secret|credential|session|sessionid|jwt|code|ticket)(?:$|[-_.])", re.I
)


def canonicalize_url(value: object) -> str | None:
    raw = str(value or "").strip()
    if re.search(r"[\s\x00-\x1f\x7f\\]", raw):
        return None
    try:
        parts = urlsplit(raw)
        port = parts.port
    except ValueError:
        return None
    hostname = parts.hostname or ""
    if (
        parts.scheme not in ("http", "https")
        or parts.username is not None
        or not valid_host(hostname)
        or parts.netloc.endswith(":")
        or port == 0
    ):
        return None
    if port and port != (443 if parts.scheme == "https" else 80):
        hostname = f"{hostname}:{port}"
    query = "&".join(
        param for param in parts.query.split("&")
        if not _PRIVATE_PARAM.search(unquote_plus(param.partition("=")[0]))
    )
    return urlunsplit((parts.scheme, hostname, parts.path or "/", query, ""))


def normalize_entry(entry: feedparser.FeedParserDict, source: Source, fetched_at: datetime) -> FeedItem:
    url = canonicalize_url(entry.get("link"))
    title = clean_text(entry.get("title"), max_length=500)
    published_at = _entry_datetime(entry)
    identity = url or f"{source.source_id}|{(title or '').casefold()}|{published_at}"
    item_id = hashlib.sha256(identity.encode("utf-8")).hexdigest()[:24]
    return FeedItem(
        id=item_id,
        source_id=source.source_id,
        source_name=source.name,
        title=title,
        url=url,
        published_at=published_at,
        summary=clean_text(entry.get("summary") or entry.get("description")),
        author=clean_text(entry.get("author"), max_length=300),
        fetched_at=fetched_at,
    )


async def _read_limited(response: httpx.Response) -> bytes:
    content = bytearray()
    async for chunk in response.aiter_bytes():
        content.extend(chunk)
        if len(content) > MAX_FEED_BYTES:
            raise FeedError(f"feed exceeds {MAX_FEED_BYTES} bytes")
    return bytes(content)


def _raise_fetch_error(
    source: Source,
    *,
    started: float,
    status_code: int | None,
    message: str,
    cause: BaseException | None = None,
) -> NoReturn:
    LOGGER.warning(
        "feed_fetch_failure",
        extra={
            "source": source.source_id,
            "http_status": status_code,
            "duration_ms": round((time.perf_counter() - started) * 1000),
            "item_count": 0,
            "error": message,
        },
    )
    if cause is not None:
        raise FeedError(message) from cause
    raise FeedError(message)


async def fetch_source(client: httpx.AsyncClient, source: Source) -> list[FeedItem]:
    started = time.perf_counter()
    status_code: int | None = None
    try:
        url = source.feed_url
        host = feed_host(url)
        for redirects in range(MAX_REDIRECTS + 1):
            async with client.stream("GET", url, follow_redirects=False) as response:
                status_code = response.status_code
                if status_code not in (301, 302, 303, 307, 308):
                    response.raise_for_status()
                    body = await _read_limited(response)
                    break
                if redirects == MAX_REDIRECTS:
                    raise FeedError("too many redirects")
                location = response.headers.get("location", "")
                if not location or re.search(r"[\s\x00-\x1f\x7f\\?#]", location):
                    raise FeedError("invalid redirect")
                try:
                    url = urljoin(url, location)
                    if feed_host(url) != host or httpx.URL(url).host != host:
                        raise FeedError("untrusted redirect")
                except ValueError:
                    raise FeedError("invalid redirect") from None
        parsed = await asyncio.to_thread(feedparser.parse, io.BytesIO(body))
        if parsed.bozo and not parsed.entries:
            exception_name = type(parsed.bozo_exception).__name__
            raise FeedError(f"malformed feed ({exception_name})")
        fetched_at = datetime.now(timezone.utc)
        items = [normalize_entry(entry, source, fetched_at) for entry in parsed.entries]
        LOGGER.info(
            "feed_fetch_success",
            extra={
                "source": source.source_id,
                "http_status": status_code,
                "duration_ms": round((time.perf_counter() - started) * 1000),
                "item_count": len(items),
            },
        )
        return items
    except FeedError as exc:
        _raise_fetch_error(
            source,
            started=started,
            status_code=status_code,
            message=str(exc),
            cause=exc,
        )
    except httpx.HTTPStatusError as exc:
        _raise_fetch_error(
            source,
            started=started,
            status_code=exc.response.status_code,
            message=f"HTTP {exc.response.status_code}",
            cause=exc,
        )
    except httpx.TimeoutException as exc:
        _raise_fetch_error(source, started=started, status_code=status_code, message="request timed out", cause=exc)
    except httpx.HTTPError as exc:
        _raise_fetch_error(
            source,
            started=started,
            status_code=status_code,
            message=f"network error ({type(exc).__name__})",
            cause=exc,
        )
    except Exception as exc:
        _raise_fetch_error(
            source,
            started=started,
            status_code=status_code,
            message=f"parse error ({type(exc).__name__})",
            cause=exc,
        )


async def fetch_source_with_deadline(client: httpx.AsyncClient, source: Source) -> list[FeedItem]:
    """Fetch one source with a hard end-to-end deadline."""
    started = time.perf_counter()
    try:
        return await asyncio.wait_for(fetch_source(client, source), timeout=FETCH_TIMEOUT_SECONDS)
    except TimeoutError as exc:
        _raise_fetch_error(
            source,
            started=started,
            status_code=None,
            message="source deadline exceeded",
            cause=exc,
        )


@dataclass(slots=True)
class FetchBatch:
    items: list[FeedItem]
    failures: list[SourceFailure]


@dataclass(slots=True)
class _CacheEntry:
    expires_at: float
    items: list[FeedItem] | None
    failure: SourceFailure | None


class FeedAggregator:
    def __init__(self, *, cache_ttl_seconds: int = CACHE_TTL_SECONDS) -> None:
        self.cache_ttl_seconds = cache_ttl_seconds
        self._cache: dict[str, _CacheEntry] = {}
        self._lock = asyncio.Lock()

    async def collect(self, sources: Iterable[Source]) -> FetchBatch:
        selected = list(sources)
        now_mono = time.monotonic()
        cached: dict[str, _CacheEntry] = {}
        missing: list[Source] = []
        async with self._lock:
            for source in selected:
                entry = self._cache.get(source.source_id)
                if entry and entry.expires_at > now_mono:
                    cached[source.source_id] = entry
                else:
                    missing.append(source)

        if missing:
            timeout = httpx.Timeout(FETCH_TIMEOUT_SECONDS)
            async with httpx.AsyncClient(
                timeout=timeout,
                follow_redirects=False,
                headers={"User-Agent": USER_AGENT, "Accept": "application/rss+xml, application/atom+xml, application/xml, text/xml, */*"},
            ) as client:
                results = await asyncio.gather(
                    *(fetch_source_with_deadline(client, source) for source in missing),
                    return_exceptions=True,
                )
            expires_at = time.monotonic() + self.cache_ttl_seconds
            async with self._lock:
                for source, result in zip(missing, results, strict=True):
                    if isinstance(result, BaseException):
                        message = str(result) if isinstance(result, FeedError) else "unexpected feed error"
                        failure = SourceFailure(source_id=source.source_id, name=source.name, error=message)
                        entry = _CacheEntry(expires_at, None, failure)
                    else:
                        entry = _CacheEntry(expires_at, result, None)
                    self._cache[source.source_id] = entry
                    cached[source.source_id] = entry

        items: list[FeedItem] = []
        failures: list[SourceFailure] = []
        for source in selected:
            entry = cached[source.source_id]
            if entry.failure:
                failures.append(entry.failure)
            elif entry.items:
                items.extend(entry.items)
        return FetchBatch(items=items, failures=failures)


def filter_and_deduplicate(items: Iterable[FeedItem], *, now: datetime, hours: int) -> list[FeedItem]:
    if now.tzinfo is None:
        raise ValueError("now must be timezone-aware")
    cutoff = now.astimezone(timezone.utc) - timedelta(hours=hours)
    deduplicated: dict[str, FeedItem] = {}
    fallback_seen: set[str] = set()
    for item in items:
        published = item.published_at
        if published is None or published.astimezone(timezone.utc) < cutoff or published > now.astimezone(timezone.utc):
            continue
        if item.url:
            key = canonicalize_url(item.url) or item.url
            if key in deduplicated:
                continue
            deduplicated[key] = item
        else:
            fallback = f"{item.source_id}|{(item.title or '').strip().casefold()}"
            if fallback in fallback_seen:
                continue
            fallback_seen.add(fallback)
            deduplicated[f"fallback:{fallback}"] = item
    return sorted(
        deduplicated.values(),
        key=lambda item: item.published_at or datetime.min.replace(tzinfo=timezone.utc),
        reverse=True,
    )
