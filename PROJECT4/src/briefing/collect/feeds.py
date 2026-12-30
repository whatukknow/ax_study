"""RSS 가져오기와 해석. 피드 내용은 믿을 수 없는 입력으로 다룬다. 기사 본문은 가져오지 않는다."""
import codecs
import hashlib
import html
import re
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from urllib.parse import urlsplit

import httpx

from briefing.collect.sources import Source
from briefing.models import Article

KST = timezone(timedelta(hours=9))
MAX_BYTES = 3_000_000  # 피드 하나의 최대 크기
MAX_SUMMARY = 500
MAX_ITEMS = 200        # 피드 하나에서 읽는 항목 수 상한
MAX_FIELD = 10_000     # 태그 정리 전에 자르는 길이 (정규식 처리 시간 제한)
MAX_URL = 2_000


async def fetch(url: str) -> bytes:
    headers = {"User-Agent": "Mozilla/5.0 (finance-briefing RSS reader)"}
    async with httpx.AsyncClient(timeout=20, follow_redirects=True, headers=headers) as client:
        async with client.stream("GET", url) as response:
            response.raise_for_status()
            data = bytearray()
            async for chunk in response.aiter_bytes():
                data += chunk
                if len(data) > MAX_BYTES:
                    raise ValueError("응답이 너무 큽니다")
            return bytes(data)


def decode(data: bytes) -> str:
    """XML 선언의 인코딩을 따른다. EUC-KR은 상위 호환인 CP949로 읽는다."""
    if data.startswith((codecs.BOM_UTF16_LE, codecs.BOM_UTF16_BE)):
        return data.decode("utf-16")
    found = re.search(rb"""^[^>]*encoding=["']([A-Za-z0-9_\-]+)["']""", data[:200])
    name = found.group(1).decode().lower() if found else "utf-8-sig"
    if name in ("euc-kr", "ks_c_5601-1987", "cp949", "ms949"):
        name = "cp949"
    elif name == "utf-8":
        name = "utf-8-sig"
    try:
        return data.decode(name)
    except (UnicodeDecodeError, LookupError):
        return data.decode("cp949")  # 선언이 틀린 국내 피드 대비


def clean(text: str) -> str:
    """HTML 태그를 지우고 공백을 정리한다. 두 번 이스케이프된 피드(한국은행)도 처리한다."""
    text = html.unescape(html.unescape((text or "")[:MAX_FIELD]))
    text = re.sub(r"(?is)<(script|style)\b.*?</\1\s*>", " ", text)
    text = re.sub(r"<[A-Za-z/!?][^<>]*>", " ", text)
    return " ".join(text.split())


def parse_date(text: str) -> datetime | None:
    text = (text or "").strip()
    if not text:
        return None
    try:
        value = datetime.fromisoformat(text)
    except ValueError:
        try:
            # "+09:00" 형태는 email 해석기가 모르므로 "+0900"으로 바꾼다
            value = parsedate_to_datetime(re.sub(r"([+-]\d\d):(\d\d)$", r"\1\2", text))
        except (ValueError, TypeError, OverflowError):
            return None
    return value if value.tzinfo else value.replace(tzinfo=KST)


def _local(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


class _NoDTD(ET.TreeBuilder):
    """DTD(엔티티 선언 포함)를 만나면 해석기가 바로 중단한다. 인코딩·BOM·주석에 속지 않는다."""

    def doctype(self, name, pubid, system):
        raise ValueError("DTD가 있는 XML은 거부합니다")


def parse_feed(data: bytes, source: Source) -> list[Article]:
    """RSS 2.0, Atom, RDF를 Article 목록으로 바꾼다. 잘못된 피드는 ValueError."""
    if len(data) > MAX_BYTES:
        raise ValueError("응답이 너무 큽니다")
    text = decode(data).lstrip()
    text = re.sub(r"^<\?xml.*?\?>", "", text, flags=re.S)
    try:
        root = ET.fromstring(text, parser=ET.XMLParser(target=_NoDTD()))
    except ET.ParseError as error:
        raise ValueError("XML을 해석할 수 없습니다") from error
    if _local(root.tag) not in ("rss", "feed", "RDF"):
        raise ValueError("RSS/Atom 문서가 아닙니다")

    articles = []
    for node in root.iter():
        if _local(node.tag) not in ("item", "entry"):
            continue
        if len(articles) >= MAX_ITEMS:
            break
        fields: dict[str, str] = {}
        link = ""
        for child in node:
            name = _local(child.tag)
            value = "".join(child.itertext()).strip()
            if name == "link":
                # Atom은 href 속성, RSS는 본문
                if child.get("rel", "alternate") == "alternate":
                    link = link or child.get("href") or value
            elif value:
                fields.setdefault(name, value)
        url = link.strip()
        try:
            parts = urlsplit(url)
        except ValueError:
            continue
        if parts.scheme not in ("http", "https") or not parts.netloc or len(url) > MAX_URL or any(
                c in '<>|"' or c.isspace() or not c.isprintable() for c in url):
            continue
        date_text = fields.get("pubDate") or fields.get("published") or fields.get("date") or fields.get("updated")
        articles.append(Article(
            id=hashlib.sha256(url.encode()).hexdigest()[:16],
            source=source.name,
            official=source.official,
            group=source.group,
            title=clean(fields.get("title", ""))[:300],
            url=url,
            summary=clean(fields.get("description") or fields.get("summary") or fields.get("content", ""))[:MAX_SUMMARY],
            published_at=parse_date(date_text),
        ))
    return articles
