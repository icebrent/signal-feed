"""API and internal data models."""

from datetime import datetime

from pydantic import BaseModel


class FeedItem(BaseModel):
    id: str
    source_id: str
    source_name: str
    title: str | None
    url: str | None
    published_at: datetime | None
    summary: str | None
    author: str | None
    fetched_at: datetime


class SourceFailure(BaseModel):
    source_id: str
    name: str
    error: str


class SourceStats(BaseModel):
    success: int
    failed: int
    failures: list[SourceFailure]


class FeedResponse(BaseModel):
    generated_at: datetime
    window_hours: int
    count: int
    sources: SourceStats
    items: list[FeedItem]
