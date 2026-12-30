"""누적 저장과 분석. 파일은 임시 폴더에만 쓴다."""
import tempfile
import unittest
from pathlib import Path

from briefing import analysis


def run(run_id, date, status="SUCCEEDED"):
    item = {"category": "UNLISTED", "sector": "AI·로봇", "headline": "투자 유치", "summary": "요약",
            "sources": ["https://a.test/1"], "article_ids": ["a"], "score": 5, "reason": "금액", "evidence": "SINGLE"}
    return {"run_id": run_id, "status": status, "briefing": {"date": date, "items": [item], "events": []}}


class AnalysisTest(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name) / "items.jsonl"

    async def test_only_successful_runs_once_and_no_inference_on_little_data(self):
        self.assertEqual(analysis.rows_from(run("r0", "2026-12-29", "REJECTED")), [])
        self.assertEqual(analysis.append(analysis.rows_from(run("r1", "2026-12-29")), self.path), 1)
        self.assertEqual(analysis.append(analysis.rows_from(run("r1", "2026-12-29")), self.path), 0)
        text = await analysis.report(analysis.load(self.path), "2026-12-29", 7)
        self.assertIn("| UNLISTED/AI·로봇 | 1 | 0 |", text)
        self.assertIn("추론하지 않습니다", text)
        self.assertIn("투자 유치", analysis.recent_history("2026-12-30", self.path))
        self.assertEqual(analysis.recent_history("2026-12-29", self.path), "")


if __name__ == "__main__":
    unittest.main()
