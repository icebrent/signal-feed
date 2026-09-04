"""Built-in feed source configuration."""

from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class Source:
    source_id: str
    name: str
    feed_url: str


SOURCES: tuple[Source, ...] = (
    Source("36kr-japan", "36Kr Japan", "https://36kr.jp/feed/"),
    Source("eetimes-japan", "EE Times Japan", "https://rss.itmedia.co.jp/rss/2.0/eetimes.xml"),
    Source("merkmal", "Merkmal", "https://merkmal-biz.jp/feed"),
    Source("insideevs", "InsideEVs", "https://insideevs.com/rss/news/all/"),
    Source("nikkei-xtech", "日経クロステック", "https://xtech.nikkei.com/rss/index.rdf"),
    Source("gizmodo-japan", "ギズモード・ジャパン", "http://www.gizmodo.jp/index.xml"),
    Source("response-technology", "レスポンス（自動車テクノロジー）", "http://response.jp/rss/technology.rdf"),
    Source("z-it-hottopics", "Z+IT HotTopics", "https://www.sbbit.jp/rss/HotTopics.rss"),
    Source("smart-mobility-jp", "スマートモビリティJP", "https://smart-mobility.jp/_rss/rss20.xml"),
    Source("autonomous-driving-lab", "自動運転ラボ", "https://jidounten-lab.com/feed"),
)

SOURCE_BY_ID = {source.source_id: source for source in SOURCES}
