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


def _linked(prefix: str, sources: list[str]) -> list[dict]:
    parts = rich_text(prefix)
    for number, url in enumerate(sources[:5], start=1):
        parts += rich_text(" ") + rich_text(f"[{number}]", url)
    return parts[:MAX_PARTS]


def _link_item(item: BriefItem) -> list[dict]:
    """제목과 링크만 보여 주는 섹션(부동산, 금융권 단건)."""
    return [block("bulleted_list_item", _linked(f"{item.headline} {EVIDENCE_LABELS[item.evidence]}", item.sources))]


def _sector_blocks(items: list[BriefItem], sectors: tuple) -> list[dict]:
    blocks = []
    for label, names in sectors:
        found = [item for item in items if (item.sector or "기타") in names]
        blocks.append(text_block("heading_2", label))
        if not found:
            blocks.append(text_block("paragraph", "특이 이슈 없음"))
        for item in found:
            blocks += _item_blocks(item)
    return blocks


LISTED_SECTORS = (("반도체", ("반도체",)), ("AI·로봇", ("AI·로봇",)), ("바이오·제약", ("바이오·제약",)),
                  ("소비재", ("소비재",)), ("기타", ("기타",)))
UNLISTED_SECTORS = (("반도체·AI·로봇", ("반도체", "AI·로봇")), ("바이오", ("바이오·제약",)),
                    ("소비재·스타트업", ("소비재", "기타")))


def _insight_blocks(briefing: Briefing) -> list[dict]:
    insight = briefing.insight
    if not insight:
        return [text_block("paragraph", "생성하지 않음")]

    def claim(c):
        return block("bulleted_list_item", _linked(f"{c.text} (확신도 {c.confidence})", c.sources))

    blocks = [text_block("heading_2", "오늘의 핵심 테제"), claim(insight.thesis)]
    for title, claims in (("돈의 흐름", insight.money_flow), ("비상장 시그널", insight.unlisted),
                          ("리스크와 반전 조건", insight.risks), ("오늘 확인할 것", insight.checklist)):
        if claims:
            blocks.append(text_block("heading_2", title))
            blocks += [claim(c) for c in claims]
    if insight.sectors:
        blocks.append(text_block("heading_2", "섹터별 관점"))
        for view in insight.sectors:
            blocks.append(text_block("heading_3", f"{view.sector} (확신도 {view.confidence})"))
            for label, value in (("늘려 볼 재료", view.for_more), ("반대 근거", view.for_less),
                                 ("그래서 뭐가 달라지나", view.so_what)):
                if value:
                    blocks.append(text_block("bulleted_list_item", f"{label}: {value}"))
            blocks.append(block("paragraph", _linked("근거", view.sources)))
    blocks.append(text_block("paragraph", DISCLAIMER))
    return blocks


def build_blocks(briefing: Briefing) -> list[dict]:
    blocks = [text_block("paragraph", f"{briefing.date} 브리핑, 총 {len(briefing.items)}건")]
    by_category = {c: [item for item in briefing.items if item.category == c] for c in Category}

    for category, title, render in (
        (Category.MACRO, "1. 아침 주요 경제뉴스", _item_blocks),
        (Category.REALESTATE, "2. 부동산 주요뉴스", _link_item),
        (Category.DEAL, "3. 금융권 단건: PEF·M&A·인사·규제", _link_item),
    ):
        blocks.append(text_block("heading_1", title))
        if not by_category[category]:
            blocks.append(text_block("paragraph", "해당 기사 없음"))
        for item in by_category[category]:
            blocks += render(item)

    blocks.append(text_block("heading_1", "4. [상장사] 섹터 데일리"))
    blocks += _sector_blocks(by_category[Category.LISTED], LISTED_SECTORS)
    blocks.append(text_block("heading_1", "5. [비상장사] 섹터 데일리"))
    blocks += _sector_blocks(by_category[Category.UNLISTED], UNLISTED_SECTORS)

    if briefing.filings:
        blocks.append(text_block("heading_2", "상장사 주요 공시 (DART)"))
        blocks += [block("bulleted_list_item", _linked(f"{e.date} {e.title}", e.sources)) for e in briefing.filings]

    blocks.append(text_block("heading_1", "6. 모닝브리핑 수치"))
    blocks += [text_block("bulleted_list_item", line) for line in briefing.market] or [
        text_block("paragraph", "수치 없음")]

    blocks.append(text_block("heading_1", "7. 앞으로의 일정"))
    if not briefing.events:
        blocks.append(text_block("paragraph", "기사에서 확인한 일정 없음"))
    blocks += [block("bulleted_list_item", _linked(f"{e.date} {e.title}", e.sources)) for e in briefing.events]

    blocks.append(text_block("heading_1", "8. 오늘의 인사이트"))
    blocks += _insight_blocks(briefing)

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
