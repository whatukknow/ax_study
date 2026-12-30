import json
import os
import unittest
from unittest.mock import patch

from briefing.collect.openapi import dart_filings, korea_lines, release_calendar

NO_KEYS = {"ECOS_API_KEY": "", "DATA_GO_KR_KEY": "", "DATA_GO_KR_GOLD_KEY": "", "DART_API_KEY": "", "FRED_API_KEY": ""}


def server(answers):
    urls = []

    async def fetcher(url):
        urls.append(url)
        for part, data in answers.items():
            if part in url:
                return json.dumps(data).encode()
        raise OSError("unexpected")

    return fetcher, urls


class OpenApiTest(unittest.IsolatedAsyncioTestCase):
    async def test_without_keys_nothing_is_called(self):
        fetcher, urls = server({})
        with patch.dict(os.environ, NO_KEYS):
            self.assertEqual(await korea_lines("2026-12-30", fetcher), [])
            self.assertEqual(await dart_filings("2026-12-30", fetcher), [])
            self.assertEqual(await release_calendar("2026-12-30", fetcher), [])
        self.assertEqual(urls, [])

    async def test_korea_lines_show_change_and_date(self):
        rows = [{"TIME": "20261229", "DATA_VALUE": "3.50"}, {"TIME": "20261228", "DATA_VALUE": "3.53"}]
        items = [{"basDt": d, "clpr": c, "idxNm": "코스피", "itmsNm": "금 99.99_1kg"}
                 for d, c in (("20261228", "100"), ("20261229", "110"))]
        fetcher, _ = server({"ecos": {"StatisticSearch": {"row": rows}},
                             "data.go.kr": {"response": {"body": {"items": {"item": items}}}}})
        with patch.dict(os.environ, {**NO_KEYS, "ECOS_API_KEY": "k", "DATA_GO_KR_KEY": "a+b"}):
            lines = await korea_lines("2026-12-30", fetcher)
        self.assertIn("국고채 3년: 3.50% (-3bp, 2026-12-29 기준)", lines)
        self.assertIn("코스피: 110.00 (+10.00%, 2026-12-29 기준)", lines)
        self.assertIn("금(원/g): 110.00 (+10.00%, 2026-12-29 기준)", lines)
        self.assertIn("코스닥: 가져오지 못함", lines)

    async def test_only_money_filings_are_kept(self):
        rows = [{"corp_name": "가", "report_nm": "단일판매ㆍ공급계약체결", "rcept_no": "1", "rcept_dt": "20261230"},
                {"corp_name": "나", "report_nm": "임원ㆍ주요주주특정증권등소유상황보고서", "rcept_no": "2", "rcept_dt": "20261230"},
                {"corp_name": "다", "report_nm": "[기재정정]유상증자결정", "rcept_no": "3", "rcept_dt": "20261230"}]
        fetcher, _ = server({"corp_cls=Y": {"status": "000", "total_page": 1, "list": rows},
                             "corp_cls=K": {"status": "013"}})
        with patch.dict(os.environ, {**NO_KEYS, "DART_API_KEY": "k"}):
            found = await dart_filings("2026-12-30", fetcher)
        self.assertEqual([e.title for e in found], ["가 · 단일판매ㆍ공급계약체결"])
        self.assertTrue(found[0].sources[0].endswith("rcpNo=1"))

    async def test_release_calendar_keeps_major_future_releases(self):
        dates = [{"release_id": 10, "release_name": "Consumer Price Index", "date": "2027-01-13"},
                 {"release_id": 11, "release_name": "Some Other Release", "date": "2027-01-05"},
                 {"release_id": 50, "release_name": "Employment Situation", "date": "2026-12-01"}]
        fetcher, _ = server({"releases/dates": {"release_dates": dates}})
        with patch.dict(os.environ, {**NO_KEYS, "FRED_API_KEY": "k"}):
            found = await release_calendar("2026-12-30", fetcher)
        self.assertEqual([(e.date, e.title) for e in found], [("2027-01-13", "미국 소비자물가(CPI) 발표")])


if __name__ == "__main__":
    unittest.main()
