"""Built-in feed source configuration."""

import re
from dataclasses import dataclass
from urllib.parse import urlsplit


def valid_host(host: str) -> bool:
    try:
        ascii_host = host.encode("idna").decode("ascii")
    except UnicodeError:
        return False
    return len(ascii_host) <= 253 and all(
        re.fullmatch(r"[a-zA-Z0-9](?:[a-zA-Z0-9-]{0,61}[a-zA-Z0-9])?", label)
        for label in ascii_host.split(".")
    )


def feed_host(url: str) -> str:
    try:
        parts = urlsplit(url)
        if (
            parts.scheme == "https"
            and parts.username is None
            and parts.port in (None, 443)
            and not parts.netloc.endswith(":")
            and valid_host(parts.hostname or "")
            and not re.search(r"[\s\x00-\x1f\x7f\\?#]", url)
        ):
            return parts.hostname or ""
    except ValueError:
        pass
    raise ValueError("expected a public HTTPS feed URL without credentials or parameters")


@dataclass(frozen=True, slots=True)
class Source:
    source_id: str
    name: str
    feed_url: str

    def __post_init__(self) -> None:
        feed_host(self.feed_url)


SOURCES: tuple[Source, ...] = (
    Source("36kr-japan", "36Kr Japan", "https://36kr.jp/feed/"),
    Source("eetimes-japan", "EE Times Japan", "https://rss.itmedia.co.jp/rss/2.0/eetimes.xml"),
    Source("merkmal", "Merkmal", "https://merkmal-biz.jp/feed"),
    Source("insideevs", "InsideEVs", "https://insideevs.com/rss/news/all/"),
    Source("nikkei-xtech", "日経クロステック", "https://xtech.nikkei.com/rss/index.rdf"),
    Source("gizmodo-japan", "ギズモード・ジャパン", "https://www.gizmodo.jp/feed/index.xml"),
    Source("response-technology", "レスポンス（自動車テクノロジー）", "https://response.jp/rss/technology.rdf"),
    Source("z-it-hottopics", "Z+IT HotTopics", "https://www.sbbit.jp/rss/HotTopics.rss"),
    Source("smart-mobility-jp", "スマートモビリティJP", "https://smart-mobility.jp/_rss/rss20.xml"),
    Source("autonomous-driving-lab", "自動運転ラボ", "https://jidounten-lab.com/feed"),
)

SOURCE_BY_ID = {source.source_id: source for source in SOURCES}
