"""인사이트 단계: 근거 없는 주장과 금지 표현을 버리는지 확인한다."""
import tempfile
import unittest
from pathlib import Path

from briefing.collect.insight import analyze
from briefing.collect.market import describe
from briefing.collect.pipeline import manual_events
from briefing.models import BriefItem, Briefing

BRIEFING = Briefing(date="2026-12-30", items=[BriefItem(
    category="MACRO", headline="금리 동결", summary="요약", evidence="SINGLE",
    sources=["https://a.test/1"], article_ids=["a"])])


def claim(text, refs):
    return {"text": text, "confidence": "아주 높음", "refs": refs}


class FakeAnalyst:
    def __init__(self, thesis):
        self.thesis = thesis

    def with_structured_output(self, schema):
        return self

    async def ainvoke(self, messages):
        return {"thesis": self.thesis, "sectors": [], "unlisted": [], "checklist": [],
                "money_flow": [claim("자금이 채권으로 갈 가능성", [0]), claim("근거 없는 주장", [9]),
                               claim("A사는 상장 임박", [0])],
                "risks": [claim("지금 매수 추천", [0])],
                "events": [{"date": "2027-01-15", "title": "금통위", "sector": "", "refs": [0]},
                           {"date": "2030-12-31", "title": "사업 종료", "sector": "", "refs": [0]},
                           {"date": "2026-12-01", "title": "지난 일정", "sector": "", "refs": [0]},
                           {"date": "내년 초", "title": "모호", "sector": "", "refs": [0]}]}


class InsightTest(unittest.IsolatedAsyncioTestCase):
    async def test_only_cited_and_allowed_claims_remain(self):
        insight, events = await analyze(FakeAnalyst(claim("금리 흐름", [0])), BRIEFING)
        self.assertEqual([c.text for c in insight.money_flow], ["자금이 채권으로 갈 가능성"])
        self.assertEqual(insight.thesis.confidence, "낮음")  # 모르는 확신도는 낮게
        self.assertEqual(insight.thesis.sources, ["https://a.test/1"])
        self.assertEqual(insight.risks, [])
        self.assertEqual([e.title for e in events], ["금통위"])

    async def test_uncited_thesis_is_an_error(self):
        with self.assertRaises(ValueError):
            await analyze(FakeAnalyst(claim("근거 없음", [])), BRIEFING)

    def test_manual_calendar_keeps_only_coming_week(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "calendar.csv"
            path.write_text("date,title,sector\n2026-12-31,납회일,\n2026-12-01,지난 일,\n틀린날짜,x,\n", "utf-8")
            self.assertEqual([e.title for e in manual_events(path, "2026-12-30")], ["납회일"])

    def test_market_line_shows_change_and_date(self):
        csv = "observation_date,DGS10\n2026-12-24,5.00\n2026-12-25,\n2026-12-28,5.04\n"
        self.assertEqual(describe("미 국채 10년", True, csv), "미 국채 10년: 5.04% (+4bp, 2026-12-28 기준)")


if __name__ == "__main__":
    unittest.main()
