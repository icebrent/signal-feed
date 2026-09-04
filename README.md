# Signal Feed

A lightweight stateless RSS aggregation endpoint designed for AI-assisted reading and analysis.

Signal Feed fetches a fixed, trusted set of RSS, Atom, and RDF feeds and exposes recent normalized entries as server-rendered HTML or JSON. It does not crawl article pages or perform AI analysis.

## Architecture

```text
RSS feeds
   ↓
concurrent fetch
   ↓
parse
   ↓
normalize
   ↓
rolling time filter
   ↓
request-time deduplicate
   ↓
HTML / JSON
```

The service is stateless and has no database. A five-minute in-process cache reduces repeated upstream requests; restarting the process simply clears it. One source failure does not prevent successful sources from being returned.

## Current Sources

| Source ID | Name | Feed URL |
| --- | --- | --- |
| `36kr-japan` | 36Kr Japan | https://36kr.jp/feed/ |
| `eetimes-japan` | EE Times Japan | https://rss.itmedia.co.jp/rss/2.0/eetimes.xml |
| `merkmal` | Merkmal | https://merkmal-biz.jp/feed |
| `insideevs` | InsideEVs | https://insideevs.com/rss/news/all/ |
| `nikkei-xtech` | 日経クロステック | https://xtech.nikkei.com/rss/index.rdf |
| `gizmodo-japan` | ギズモード・ジャパン | http://www.gizmodo.jp/index.xml |
| `response-technology` | レスポンス（自動車テクノロジー） | http://response.jp/rss/technology.rdf |
| `z-it-hottopics` | Z+IT HotTopics | https://www.sbbit.jp/rss/HotTopics.rss |
| `smart-mobility-jp` | スマートモビリティJP | https://smart-mobility.jp/_rss/rss20.xml |
| `autonomous-driving-lab` | 自動運転ラボ | https://jidounten-lab.com/feed |

Source configuration is maintained in `app/sources.py`. Clients cannot submit arbitrary feed URLs.

## Local Development

Python 3.11 or newer is required.

```powershell
python -m venv .venv
.venv\Scripts\Activate.ps1
python -m pip install -e ".[test]"
uvicorn app.main:app --reload
```

Open http://127.0.0.1:8000/. Run the offline test suite with:

```powershell
python -m pytest
```

## API

### `GET /`

Human- and AI-readable server-rendered HTML containing recent articles.

### `GET /api/feed`

JSON feed with generation time, rolling-window size, source success/failure metadata, and normalized items.

Query parameters:

- `hours`: integer from `1` to `168`; defaults to `24`. The window is measured backward from request time, not from midnight.
- `source`: one source ID or a comma-separated list, for example `insideevs,eetimes-japan`.

Examples:

```text
/api/feed
/api/feed?hours=6
/api/feed?hours=48&source=insideevs
/api/feed?source=insideevs,eetimes-japan
```

All timestamps are ISO 8601 values with an explicit UTC timezone offset. Entries without a usable publication timestamp are omitted from time-window results. The response contains safe per-source errors but never stack traces.

### `GET /api/sources`

Returns the configured source IDs, names, URLs, and configuration status. This endpoint does not fetch upstream feeds.

### `GET /health`

Returns `{"status":"ok"}` without depending on upstream feed availability.

## Operational Limits

- Upstream timeout: 15 seconds per feed.
- Maximum feed response: 5 MiB.
- Maximum requested history: 168 hours (7 days).
- Cache: process-local, five-minute TTL.
- Fetch concurrency: all selected configured sources are fetched concurrently.

## Deployment

The included Dockerfile runs as an unprivileged user and works with ordinary container platforms such as Render, Railway, Fly.io, Google Cloud Run, and similar Python hosting.

```powershell
docker build -t signal-feed .
docker run --rm -p 8000:8000 signal-feed
```

For a platform-native Python deployment, install the project and use this start command:

```text
uvicorn app.main:app --host 0.0.0.0 --port $PORT
```

No provider-specific configuration, persistent volume, Redis instance, queue, scheduler, or database is required.

## Scope

The current service only performs deterministic RSS ingestion, parsing, normalization, rolling time filtering, basic deduplication, and HTTP presentation. Scheduling, durable seen-item state, non-RSS adapters, topic filters, full-text crawling, user accounts, and LLM-based analysis are intentionally deferred.
