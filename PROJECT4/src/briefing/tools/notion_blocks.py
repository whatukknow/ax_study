"""Briefing을 Notion 블록 목록으로 바꾼다."""
import json

from briefing.models import BriefItem, Briefing, Category, Evidence

# 마지막 블록. 이 문구가 있어야 보고서가 끝까지 작성된 것이다.
END_MARKER = "- 보고서 끝 -"
DISCLAIMER = "(교육용 시나리오, 투자 권유 아님)"
EVIDENCE_LABELS = {
    Evidence.OFFICIAL: "[공식 발표]",
    Evidence.MULTI: "[복수 매체]",
    Evidence.SINGLE: "[단일 매체]",
}
TEXT_LIMIT = 1000  # Notion 한도(2000자)보다 넉넉히 작게
MAX_PARTS = 100  # rich_text 배열 한도
MAX_BLOCKS = 100  # 요청당 블록 한도
MAX_BYTES = 400_000  # 요청 본문 한도(500KB)보다 작게


def rich_text(text: str, url: str = "") -> list[dict]:
    parts = [text[i : i + TEXT_LIMIT] for i in range(0, len(text), TEXT_LIMIT)][:MAX_PARTS]
    result = []
    for part in parts:
        content = {"content": part}
        if url.startswith(("http://", "https://")) and len(url) <= 2000:
            content["link"] = {"url": url}
        result.append({"type": "text", "text": content})
    return result


def block(kind: str, parts: list[dict]) -> dict:
    return {"object": "block", "type": kind, kind: {"rich_text": parts}}


def text_block(kind: str, text: str) -> dict:
    return block(kind, rich_text(text))


def _item_blocks(item: BriefItem) -> list[dict]:
    blocks = [
        text_block("heading_3", item.headline),
        text_block("paragraph", f"{EVIDENCE_LABELS[item.evidence]} {item.summary}"),
    ]
    if item.market_note:
        blocks.append(text_block("paragraph", f"시장 영향: {item.market_note} {DISCLAIMER}"))
    links = rich_text("출처: ")
    for number, url in enumerate(item.sources[:30], start=1):
        links += rich_text(f"[{number}] ", "") + rich_text(url, url)[:1] + rich_text(" ")
    blocks.append(block("paragraph", links[:MAX_PARTS]))
    return blocks


def build_blocks(briefing: Briefing) -> list[dict]:
    blocks = [text_block("paragraph", f"{briefing.date} 브리핑, 총 {len(briefing.items)}건")]
    sections = [
        (Category.MACRO, "거시경제"),
        (Category.LISTED, "상장기업"),
        (Category.UNLISTED, "비상장기업"),
    ]
    for category, title in sections:
        items = [item for item in briefing.items if item.category == category]
        blocks.append(text_block("heading_1", title))
        if not items:
            blocks.append(text_block("paragraph", "해당 기사 없음"))
        if category == Category.LISTED:  # 산업별로 묶기
            for sector in sorted({item.sector or "기타" for item in items}):
                blocks.append(text_block("heading_2", sector))
                for item in items:
                    if (item.sector or "기타") == sector:
                        blocks += _item_blocks(item)
        else:
            for item in items:
                blocks += _item_blocks(item)

    # 관심 키워드는 위 항목의 제목만 다시 모아 보여 준다.
    blocks.append(text_block("heading_1", "관심 키워드"))
    hits: dict[str, list[str]] = {}
    for item in briefing.items:
        for keyword in item.watch_hits:
            hits.setdefault(keyword, []).append(item.headline)
    if not hits:
        blocks.append(text_block("paragraph", "해당 기사 없음"))
    for keyword, headlines in hits.items():
        blocks.append(text_block("heading_2", keyword))
        blocks += [text_block("bulleted_list_item", headline) for headline in headlines]

    blocks.append(text_block("paragraph", END_MARKER))
    return blocks


def split_batches(blocks: list[dict]) -> list[list[dict]]:
    """블록 수와 크기 한도에 맞게 나눈다."""
    batches: list[list[dict]] = [[]]
    size = 0
    for item in blocks:
        length = len(json.dumps(item, ensure_ascii=False).encode("utf-8"))
        if batches[-1] and (len(batches[-1]) >= MAX_BLOCKS or size + length > MAX_BYTES):
            batches.append([])
            size = 0
        batches[-1].append(item)
        size += length
    return batches
