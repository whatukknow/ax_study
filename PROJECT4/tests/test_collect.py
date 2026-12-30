"""수집 모듈 테스트. 네트워크와 실제 LLM 없이 가짜 fetcher/llm을 쓴다."""
import json
import time
import unittest
from datetime import datetime
from email.utils import format_datetime
from html import escape
from unittest.mock import patch

from briefing.collect import pipeline
from briefing.collect.feeds import KST, MAX_ITEMS, clean, parse_date, parse_feed
from briefing.collect.sources import Source
from briefing.models import Category, Evidence

NEWS = Source("신문A", "https://a.test/rss", False)
OTHER = Source("신문B", "https://b.test/rss", False)
BANK = Source("중앙은행", "https://bank.test/rss", True)


def rss(*items, encoding="utf-8"):
    body = "".join(
        f"<item><title>{escape(t)}</title><link>{escape(u)}</link><description>{escape(s)}</description>"
        + (f"<pubDate>{format_datetime(d)}</pubDate>" if d else "") + "</item>"
        for t, u, s, d in items
    )
    return f'<?xml version="1.0" encoding="{encoding}"?><rss version="2.0"><channel>{body}</channel></rss>'.encode(encoding)


def item(title, url, summary="", when="now"):
    return (title, url, summary, datetime.now(KST) if when == "now" else when)


class FakeLLM:
    """기사 하나당 group 하나. answer를 주면 그 함수의 결과를 돌려준다."""

    def __init__(self, answer=None):
        self.answer = answer
        self.calls = 0

    def with_structured_output(self, schema):
        return self

    async def ainvoke(self, messages):
        self.calls += 1
        data = json.loads(messages[1][1].split("\n", 1)[1])
        if self.answer:
            return self.answer(data)
        return {"groups": [group([a["id"]], headline=a["title"]) for a in data]}


def group(ids, decision="MACRO", headline="제목", summary="요약", note="영향 시나리오"):
    return {"article_ids": ids, "decision": decision, "sector": "통화정책",
            "headline": headline, "summary": summary, "market_note": note,
            "importance": 3, "reason": "시험"}


class ParseTest(unittest.TestCase):
    def test_rss_strips_html_and_bad_links(self):
        data = rss(item("<b>금리</b> 동결", "https://a.test/1", "&lt;p&gt;본문&amp;nbsp;요약&lt;/p&gt;"),
                   item("스크립트 링크", "javascript:alert(1)"))
        [article] = parse_feed(data, NEWS)
        self.assertEqual((article.title, article.summary), ("금리 동결", "본문 요약"))
        self.assertEqual(len(article.id), 16)
        self.assertIsNotNone(article.published_at.tzinfo)

    def test_atom_and_rdf(self):
        atom = (b'<feed xmlns="http://www.w3.org/2005/Atom"><entry><title>A</title>'
                b'<link href="https://a.test/atom"/><updated>2026-12-29T01:00:00Z</updated></entry></feed>')
        rdf = (b'<rdf:RDF xmlns:rdf="http://www.w3.org/1999/02/22-rdf-syntax-ns#" xmlns="http://purl.org/rss/1.0/"'
               b' xmlns:dc="http://purl.org/dc/elements/1.1/"><item><title>R</title><link>https://a.test/rdf</link>'
               b'<dc:date>2026-12-29T10:00:00+09:00</dc:date></item></rdf:RDF>')
        self.assertEqual(parse_feed(atom, NEWS)[0].url, "https://a.test/atom")
        self.assertEqual(parse_feed(rdf, NEWS)[0].published_at.hour, 10)

    def test_korean_encodings(self):
        for encoding in ("euc-kr", "cp949"):
            data = rss(item("환율 급등", "https://a.test/1"), encoding=encoding)
            self.assertEqual(parse_feed(data, NEWS)[0].title, "환율 급등")

    def test_rejects_dtd_hidden_by_double_bom(self):
        data = ('\ufeff\ufeff<!DOCTYPE rss [<!ENTITY a "x">]><rss><channel><item><title>&a;</title>'
                "<link>https://a.test/1</link></item></channel></rss>").encode()
        with self.assertRaises(ValueError):
            parse_feed(data, NEWS)

    def test_many_leading_comments_are_fast(self):
        started = time.monotonic()
        parse_feed(("<!--x-->" * 40 + "<rss></rss>").encode(), NEWS)
        self.assertLess(time.monotonic() - started, 2)

    def test_unclosed_tags_are_fast(self):
        started = time.monotonic()
        clean("<script " * 300_000)
        self.assertLess(time.monotonic() - started, 5)

    def test_bad_date_item_count_and_url_limits(self):
        self.assertIsNone(parse_date("Mon, 1 Jan 99999999999999999999 00:00:00 +0900"))
        many = rss(*(item("t", f"https://a.test/{n}") for n in range(MAX_ITEMS + 5)))
        self.assertEqual(len(parse_feed(many, NEWS)), MAX_ITEMS)
        bad = rss(item("긴 링크", "https://a.test/" + "x" * 3000), item("탭 링크", "https://a.test/a\tb"))
        self.assertEqual(parse_feed(bad, NEWS), [])

    def test_rejects_dtd_and_oversize(self):
        bomb = b'<?xml version="1.0"?><!-- c --><!DOCTYPE r [<!ENTITY a "aaaa">]><rss>&a;</rss>'
        for data in (bomb, b"x" * 3_000_001, b"<html></html>"):
            with self.assertRaises(ValueError):
                parse_feed(data, NEWS)


class PipelineTest(unittest.IsolatedAsyncioTestCase):
    async def run_pipeline(self, feeds, llm=None, keywords=()):
        sources = [s for s in (BANK, NEWS, OTHER) if s.url in feeds]

        async def fetcher(url):
            if isinstance(feeds[url], Exception):
                raise feeds[url]
            return feeds[url]

        with patch.object(pipeline, "SOURCES", sources):
            return await pipeline.build_briefing(
                datetime.now(KST).date().isoformat(), llm=llm or FakeLLM(),
                watch_keywords=list(keywords), fetcher=fetcher)

    async def test_screening(self):
        old = datetime(2020, 1, 1, tzinfo=KST)
        result = await self.run_pipeline({NEWS.url: rss(
            item("기준금리 동결 결정", "https://a.test/1"),
            item("기준금리 동결 결정", "https://a.test/1"),
            item("기준금리 동결 결정!", "https://a.test/2"),
            item("오래된 기사", "https://a.test/3", when=old),
            item("날짜 없는 반도체 수출 증가", "https://a.test/4", when=None),
            item("[광고] 대출 상품", "https://a.test/5"),
            item("", "https://a.test/6"),
        )})
        self.assertEqual(result.collected, 7)
        self.assertEqual(result.dropped, {"중복 URL": 1, "중복 제목": 1, "기간 밖": 1, "광고성": 1, "제목 없음": 1})
        self.assertEqual(len(result.items), 2)

    async def test_numbers_keep_titles_apart(self):
        result = await self.run_pipeline({NEWS.url: rss(
            item("2026년 10월 가중평균금리", "https://a.test/1"),
            item("2026년 11월 가중평균금리", "https://a.test/2"))})
        self.assertEqual(len(result.items), 2)

    async def test_evidence_sources_and_watch_hits(self):
        def together(data):
            return {"groups": [group([a["id"] for a in data], note="지금 매수 추천")]}

        news = rss(item("삼성전자 투자 확대", "https://a.test/1"))
        other = rss(item("반도체 대규모 증설 발표", "https://b.test/1"))
        single = await self.run_pipeline({NEWS.url: news}, keywords=["삼성전자", "환율"])
        self.assertEqual(single.items[0].evidence, Evidence.SINGLE)
        self.assertEqual(single.items[0].watch_hits, ["삼성전자"])
        self.assertEqual(single.items[0].category, Category.MACRO)

        multi = await self.run_pipeline({NEWS.url: news, OTHER.url: other}, FakeLLM(together))
        self.assertEqual(multi.items[0].evidence, Evidence.MULTI)
        self.assertEqual(sorted(multi.items[0].sources), ["https://a.test/1", "https://b.test/1"])
        self.assertEqual(multi.items[0].market_note, "")  # 매매 권유는 지운다

        bank = rss(item("삼성전자 투자 확대", "https://bank.test/1"))
        official = await self.run_pipeline({NEWS.url: news, BANK.url: bank})
        self.assertEqual(official.items[0].evidence, Evidence.OFFICIAL)
        self.assertEqual(len(official.items[0].sources), 2)  # 제목 중복도 출처로 남는다

    async def test_llm_exclusion_and_category_cap(self):
        titles = ["금리", "환율", "물가", "고용", "수출", "수입", "재정", "가계부채", "부동산", "국채", "유가", "통화", "증시"]
        feeds = {NEWS.url: rss(*(item(f"{t} 동향", f"https://a.test/{n}") for n, t in enumerate(titles)))}

        def answer(data):
            return {"groups": [group([data[0]["id"]], "OPINION", "", "")]
                    + [group([a["id"]]) for a in data[1:]]}

        result = await self.run_pipeline(feeds, FakeLLM(answer))
        self.assertEqual(len(result.items), pipeline.CAPS[Category.MACRO])  # 거시는 10건
        self.assertEqual(result.dropped, {"LLM 제외: 의견": 1, "분류별 한도 초과": 2})

    async def test_brag_without_money_or_rule_is_dropped(self):
        result = await self.run_pipeline({NEWS.url: rss(
            item("○○식품, 신제품 라면 출시", "https://a.test/1"),
            item("○○투자, 300억원 투자 유치 후 신제품 출시", "https://a.test/2"))})
        self.assertEqual([i.headline for i in result.items], ["○○투자, 300억원 투자 유치 후 신제품 출시"])
        self.assertEqual(result.dropped, {"홍보성(규칙)": 1})

    async def test_approval_news_is_not_brag(self):
        result = await self.run_pipeline({NEWS.url: rss(item("○○ 비만약 FDA 허가, 내년 출시 예정", "https://a.test/1"))})
        self.assertEqual(result.dropped, {})

    async def test_single_apartment_trade_is_dropped(self):
        result = await self.run_pipeline({NEWS.url: rss(
            item("중랑구 신내9진흥 전용 49.82㎡, 6억원 거래", "https://a.test/1"),
            item("서울 아파트 거래량 27% 급감", "https://a.test/2"))})
        self.assertEqual(result.dropped, {"단순 실거래": 1})

    def test_same_issue_rules(self):
        same = pipeline.same_issue
        self.assertTrue(same("국민성장펀드, 올해 34.7조원 지원 승인…목표 초과",
                             "국민성장펀드, 올해 34조7000억원 지원 결정…목표 초과"))
        self.assertTrue(same("동부건설, SK하이닉스 용인 반도체 클러스터 공사 3,213억원 수주",
                             "동부건설, SK하이닉스 용인 생산시설·변전소 공사 수주"))
        self.assertTrue(same("국민성장펀드, 올해 34.7조원 지원 승인…연간 목표 초과", "국민성장펀드, 올해 34조7000억원 공급 결정"))
        self.assertTrue(same("잠실주공5단지, 재건축초과이익 부담금 1조968억원 통지", "잠실주공5단지 재건축 부담금 예정액 1조원 넘어"))
        self.assertFalse(same("국민성장펀드, 3개 사업 1조2500억원 지원 승인",
                              "국민성장펀드, 올해 34.7조원 지원 승인…목표 초과"))

    async def test_same_issue_across_sections_appears_once(self):
        def split(data):
            return {"groups": [group([data[0]["id"]], "MACRO", "미국 하원, 반도체 수출통제 법안 만장일치 가결"),
                               group([data[1]["id"]], "DEAL", "美 하원, 반도체 수출통제 법안 가결")]}

        result = await self.run_pipeline({NEWS.url: rss(item("법안 처리", "https://a.test/1"),
                                                        item("의회 표결", "https://a.test/2"))}, FakeLLM(split))
        self.assertEqual(len(result.items), 1)
        self.assertEqual(result.dropped, {"같은 이슈 중복": 1})

    async def test_unknown_sector_becomes_etc_and_sector_cap(self):
        names = ["알파", "브라보", "찰리", "델타", "에코", "폭스"]

        def unlisted(data):
            return {"groups": [group([a["id"]], "UNLISTED", a["title"]) for a in data]}

        result = await self.run_pipeline({NEWS.url: rss(
            *(item(f"{n} 투자 유치", f"https://a.test/{k}") for k, n in enumerate(names)))}, FakeLLM(unlisted))
        self.assertEqual({i.sector for i in result.items}, {"기타"})
        self.assertEqual(len(result.items), pipeline.SECTOR_CAP[Category.UNLISTED])

    async def test_invalid_llm_output(self):
        feeds = {NEWS.url: rss(item("금리 동결", "https://a.test/1"))}
        answers = [
            lambda data: {"groups": [group(["없는id"])]},
            lambda data: {"groups": [group([data[0]["id"]]), group([data[0]["id"]])]},
            lambda data: {"groups": []},
            lambda data: {"groups": [group([data[0]["id"]], headline="")]},
            lambda data: None,
        ]
        for answer in answers:
            llm = FakeLLM(answer)
            with self.assertRaises(ValueError):
                await self.run_pipeline(feeds, llm)
            self.assertEqual(llm.calls, 1 + pipeline.MAX_RETRIES)

    async def test_title_only_item_is_marked_and_model_summary_discarded(self):
        def invent(data):
            return {"groups": [group([data[0]["id"]], headline="수출 증가", summary="반도체 덕에 30% 늘었다")]}

        for description in ("", "수출 증가"):  # 요약이 없거나 제목을 반복한 피드
            result = await self.run_pipeline(
                {NEWS.url: rss(item("수출 증가", "https://a.test/1", description))}, FakeLLM(invent))
            self.assertEqual(result.items[0].summary, "[제목만 확인] 수출 증가")

    async def test_representative_prefers_article_with_summary(self):
        seen = []

        def answer(data):
            seen.extend(data)
            return {"groups": [group([data[0]["id"]], summary="요약입니다")]}

        result = await self.run_pipeline({
            NEWS.url: rss(item("기준금리 동결 결정", "https://a.test/1")),
            OTHER.url: rss(item("기준금리 동결 결정", "https://b.test/1", "금통위가 동결했다"))}, FakeLLM(answer))
        self.assertEqual(seen[0]["summary"], "금통위가 동결했다")
        self.assertEqual(result.items[0].summary, "요약입니다")

    async def test_official_not_crowded_out_of_candidate_cap(self):
        news = rss(*(item(f"언론 기사 {n}", f"https://a.test/{n}") for n in range(20)))
        bank = rss(*(item(f"공식 발표 {n}", f"https://bank.test/{n}") for n in range(2)),
                   *(item(f"공식 자료 {n}", f"https://bank.test/d{n}") for n in range(3)))
        sent = []

        def answer(data):
            sent.extend(a["source"] for a in data)
            return {"groups": [group([a["id"]]) for a in data]}

        with patch.object(pipeline, "MAX_CANDIDATES", 10):
            result = await self.run_pipeline({BANK.url: bank, NEWS.url: news}, FakeLLM(answer))
        self.assertEqual((sent.count("중앙은행"), sent.count("신문A")), (5, 5))
        self.assertEqual(result.dropped["후보 한도 초과"], 15)

    async def test_advice_in_summary_is_excluded_and_links_removed(self):
        feeds = {NEWS.url: rss(item("반도체 전망", "https://a.test/1", "본문"))}

        def advise(data):
            return {"groups": [group([data[0]["id"]], summary="지금이 매수 적기다")]}

        result = await self.run_pipeline(feeds, FakeLLM(advise))
        self.assertEqual((result.items, result.dropped), ([], {"투자 권유 표현": 1}))

        def link(data):
            return {"groups": [group([data[0]["id"]], "LISTED", summary="참고 www.evil.test/x")
                               | {"sector": ""}]}

        [kept] = (await self.run_pipeline(feeds, FakeLLM(link))).items
        self.assertEqual((kept.summary, kept.sector), ("참고", "기타"))

    async def test_link_only_headline_is_invalid(self):
        llm = FakeLLM(lambda data: {"groups": [group([data[0]["id"]], headline="https://evil.test")]})
        with self.assertRaises(ValueError):
            await self.run_pipeline({NEWS.url: rss(item("금리 동결", "https://a.test/1"))}, llm)
        self.assertEqual(llm.calls, 1 + pipeline.MAX_RETRIES)

    async def test_one_feed_failing(self):
        result = await self.run_pipeline({
            BANK.url: TimeoutError(), NEWS.url: rss(item("금리 동결", "https://a.test/1")), OTHER.url: b"broken"})
        self.assertEqual(len(result.items), 1)
        self.assertEqual(len(result.source_errors), 2)


if __name__ == "__main__":
    unittest.main()
