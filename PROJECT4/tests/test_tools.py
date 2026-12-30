"""도구 어댑터 테스트. 가짜 transport만 쓰며 네트워크를 쓰지 않는다."""
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, patch
from urllib.parse import unquote

import httpx
import jwt
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa

from briefing.models import BriefItem, Briefing, Category, Evidence, ExternalRef
from briefing.ports import OutcomeUnknown, ToolError
from briefing.tools.factory import build_steps
from briefing.tools.notion import NotionStep
from briefing.tools.notion_blocks import END_MARKER, build_blocks, split_batches
from briefing.tools.sheets import SheetsStep
from briefing.tools.slack import SlackStep

SECRET = "xoxb-very-secret-token"


def briefing(count: int = 1) -> Briefing:
    item = BriefItem(
        category=Category.LISTED, sector="반도체", headline="<!channel> A&B",
        summary="가" * 4500, market_note="금리 상승 가능", evidence=Evidence.MULTI,
        sources=["https://example.com/a"], article_ids=["a"], watch_hits=["AI"],
    )
    return Briefing(date="2026-12-29", items=[item] * count)


class Fake:
    """요청을 기록하고 handler의 결과를 돌려준다."""

    def __init__(self, handler):
        self.handler = handler
        self.requests: list[httpx.Request] = []
        self.transport = httpx.MockTransport(self._handle)

    def _handle(self, request):
        self.requests.append(request)
        result = self.handler(request)
        if isinstance(result, type) and issubclass(result, Exception):
            raise result("boom " + SECRET, request=request)
        if isinstance(result, httpx.Response):
            return result
        return httpx.Response(200, json=result)


def end_block() -> dict:
    return {"type": "paragraph", "paragraph": {"rich_text": [{"plain_text": END_MARKER}]}}


class Base(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        self.public_key = key.public_key()
        pem = key.private_bytes(
            serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
            serialization.NoEncryption(),
        ).decode()
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        path = Path(folder.name) / "sa.json"
        path.write_text(json.dumps({"client_email": "bot@test", "private_key": pem}), encoding="utf-8")
        patcher = patch.dict(os.environ, {
            "GOOGLE_SERVICE_ACCOUNT_FILE": str(path), "GOOGLE_SHEET_ID": "sheet1",
            "GOOGLE_SHEET_TAB": "ledger", "NOTION_TOKEN": "ntn_test",
            "NOTION_PARENT_PAGE_ID": "parent", "SLACK_BOT_TOKEN": SECRET,
            "SLACK_CHANNEL_ID": "C1",
        })
        patcher.start()
        self.addCleanup(patcher.stop)
        sleeper = patch("briefing.tools.base.asyncio.sleep", new=AsyncMock())
        sleeper.start()
        self.addCleanup(sleeper.stop)


class CommonTest(Base):
    def test_order(self):
        self.assertEqual([s.name for s in build_steps()], ["sheets", "notion", "slack"])

    async def test_missing_config_names_variable(self):
        for step, name in [(SheetsStep(), "GOOGLE_SHEET_ID"), (NotionStep(), "NOTION_PARENT_PAGE_ID"),
                           (SlackStep(), "SLACK_BOT_TOKEN")]:
            with patch.dict(os.environ, {name: ""}), self.assertRaises(ToolError) as caught:
                await step.find_existing("r1")
            self.assertIn(name, str(caught.exception))

    async def test_write_error_mapping_without_retry_or_leak(self):
        cases = [
            (httpx.ConnectError, ToolError, True),
            (httpx.ConnectTimeout, ToolError, True),
            (httpx.ReadTimeout, OutcomeUnknown, None),
            (httpx.RemoteProtocolError, OutcomeUnknown, None),
            (httpx.Response(503, text=SECRET), OutcomeUnknown, None),
            (httpx.Response(408), OutcomeUnknown, None),
            (httpx.Response(429), ToolError, True),
            (httpx.Response(403, text=SECRET), ToolError, False),
            ({"ok": False, "error": "not_in_channel"}, ToolError, False),
            ({"ok": False, "error": "ratelimited"}, ToolError, True),
            ({"ok": False, "error": "internal_error"}, OutcomeUnknown, None),
        ]
        refs = {"notion": ExternalRef(id="p", url="https://notion.so/p")}
        for result, expected, retryable in cases:
            fake = Fake(lambda request: result)
            with self.assertRaises(expected) as caught:
                await SlackStep(fake.transport).execute("r1", briefing(), refs)
            self.assertEqual(len(fake.requests), 1)
            self.assertNotIn(SECRET, str(caught.exception))
            if retryable is not None:
                self.assertEqual(caught.exception.retryable, retryable)

    async def test_read_retries_are_bounded(self):
        fake = Fake(lambda request: httpx.ReadTimeout)
        with self.assertRaises(ToolError):
            await SlackStep(fake.transport).find_existing("r1")
        self.assertEqual(len(fake.requests), 3)


class SheetsTest(Base):
    def fake(self, rows):
        def handler(request):
            if request.url.host == "oauth2.googleapis.com":
                return {"access_token": "access", "expires_in": 3600}
            if request.method == "GET" and "/values/" not in str(request.url):  # 탭 목록
                return {"sheets": [{"properties": {"title": t}} for t in ("ledger", "articles")]}
            if request.method != "GET":
                return {}
            return {"values": [] if "articles" in unquote(str(request.url)) else rows}
        return Fake(handler)

    async def test_execute_signs_jwt_and_appends_raw(self):
        fake = self.fake([])
        await SheetsStep(fake.transport).execute("r1", briefing(), {})
        form = dict(httpx.QueryParams(fake.requests[0].content.decode()))
        claims = jwt.decode(form["assertion"], self.public_key, algorithms=["RS256"],
                            audience="https://oauth2.googleapis.com/token")
        self.assertEqual(claims["iss"], "bot@test")
        append, articles = [r for r in fake.requests if "googleapis.com/v4" in str(r.url) and r.method == "POST"]
        self.assertIn("'articles'!A:L:append", unquote(str(articles.url)))
        written = json.loads(articles.content)["values"]
        self.assertEqual((len(written), written[0][0], written[0][2]), (1, "r1", "RECORDED"))
        self.assertIn("'ledger'!A:E:append", unquote(str(append.url)))
        self.assertEqual(append.url.params["valueInputOption"], "RAW")
        row = json.loads(append.content)["values"][0]
        self.assertEqual(row[:4], ["r1", "2026-12-29", "RECORDED", 1])

    async def test_compensate_marks_cancelled(self):
        rows = [["run_id", "date", "status"], ["r1", "d", "RECORDED", "1", "t"]]
        fake = self.fake(rows)
        step = SheetsStep(fake.transport)
        ref = await step.find_existing("r1")
        await step.compensate(ref)
        update = [r for r in fake.requests if r.method == "PUT"][-1]
        self.assertIn("C2:E2", unquote(str(update.url)))
        self.assertEqual(json.loads(update.content)["values"][0][:2], ["CANCELLED", None])
        rows[1][2] = "CANCELLED"
        self.assertTrue(await step.is_compensated(ref))
        self.assertFalse(await step.verify(ref))
        self.assertIsNone(await step.find_existing("r1"))


class NotionTest(Base):
    def test_blocks_respect_limits(self):
        batches = split_batches(build_blocks(briefing(60)))
        self.assertGreater(len(batches), 1)
        for batch in batches:
            self.assertLessEqual(len(batch), 100)
            for block in batch:
                parts = block[block["type"]]["rich_text"]
                self.assertLessEqual(len(parts), 100)
                self.assertTrue(all(len(p["text"]["content"]) <= 2000 for p in parts))
        last = batches[-1][-1]["paragraph"]["rich_text"][0]["text"]["content"]
        self.assertEqual(last, END_MARKER)

    async def test_find_existing_paginates(self):
        def handler(request):
            if request.url.path.endswith("/children"):
                if "start_cursor" not in request.url.params:
                    return {"results": [], "has_more": True, "next_cursor": "c2"}
                child = {"id": "p1", "type": "child_page", "child_page": {"title": "브리핑 [r1]"}}
                if "/blocks/p1/" in request.url.path:
                    return {"results": [end_block()], "has_more": False}
                return {"results": [child], "has_more": False}
            return {"id": "p1", "url": "https://notion.so/p1", "in_trash": False}
        ref = await NotionStep(Fake(handler).transport).find_existing("r1")
        self.assertEqual((ref.id, ref.url), ("p1", "https://notion.so/p1"))

    async def test_find_existing_rejects_partial_page(self):
        def handler(request):
            if "/blocks/parent/" in request.url.path:
                child = {"id": "p1", "type": "child_page", "child_page": {"title": "브리핑 [r1]"}}
                return {"results": [child], "has_more": False}
            if request.url.path.endswith("/children"):
                return {"results": [], "has_more": False}
            return {"id": "p1", "in_trash": False}
        with self.assertRaises(ToolError):
            await NotionStep(Fake(handler).transport).find_existing("r1")

    async def test_find_existing_malformed_listing_is_not_absence(self):
        with self.assertRaises(ToolError):
            await NotionStep(Fake(lambda request: {}).transport).find_existing("r1")

    async def test_append_failure_trashes_page(self):
        def handler(request):
            if request.url.path.endswith("/children"):
                return httpx.ReadTimeout
            return {"id": "p1", "url": "u"}
        fake = Fake(handler)
        with self.assertRaises(ToolError):
            await NotionStep(fake.transport).execute("r1", briefing(60), {})
        self.assertEqual(json.loads(fake.requests[-1].content), {"in_trash": True})

    async def test_append_and_cleanup_failure_is_unknown(self):
        def handler(request):
            return {"id": "p1"} if request.method == "POST" else httpx.ReadTimeout
        with self.assertRaises(OutcomeUnknown):
            await NotionStep(Fake(handler).transport).execute("r1", briefing(60), {})

    async def test_verify_needs_end_marker(self):
        blocks = []

        def handler(request):
            if request.url.path.endswith("/children"):
                return {"results": blocks, "has_more": False}
            return {"in_trash": False}
        step = NotionStep(Fake(handler).transport)
        self.assertFalse(await step.verify(ExternalRef(id="p1")))
        blocks.append(end_block())
        self.assertTrue(await step.verify(ExternalRef(id="p1")))

    async def test_compensate_already_trashed(self):
        fake = Fake(lambda request: {"in_trash": True})
        step = NotionStep(fake.transport)
        await step.compensate(ExternalRef(id="p1"))
        self.assertEqual([r.method for r in fake.requests], ["GET"])
        self.assertTrue(await step.is_compensated(ExternalRef(id="p1")))


class SlackTest(Base):
    async def test_top_five_headlines(self):
        fake = Fake(lambda request: {"ok": True, "ts": "1.2"})
        refs = {"notion": ExternalRef(id="p", url="https://notion.so/p")}
        await SlackStep(fake.transport).execute("r1", briefing(7), refs)
        text = json.loads(fake.requests[0].content)["text"]
        self.assertEqual(text.count("\n- "), 5)
    async def test_execute_escapes_and_adds_marker(self):
        fake = Fake(lambda request: {"ok": True, "ts": "1.2"})
        refs = {"notion": ExternalRef(id="p", url="https://notion.so/p")}
        ref = await SlackStep(fake.transport).execute("r1", briefing(), refs)
        body = json.loads(fake.requests[0].content)
        self.assertEqual(ref.id, "1.2")
        self.assertIn("&lt;!channel&gt; A&amp;B", body["text"])
        self.assertIn("<https://notion.so/p|", body["text"])
        self.assertFalse(body["unfurl_links"] or body["unfurl_media"])
        self.assertEqual(body["text"].split("\n")[-1], "run: r1")
        self.assertNotIn("metadata", body)

    async def test_find_verify_compensate(self):
        copied = {"ts": "1.3", "text": "run: r1"}  # 사람이 붙여 넣은 글
        message = {"ts": "1.2", "bot_id": "B1", "text": "브리핑\nrun: r1"}
        messages = [copied, message]

        def handler(request):
            if request.url.path.endswith("chat.delete"):
                return {"ok": False, "error": "message_not_found"}
            return {"ok": True, "messages": messages}
        fake = Fake(handler)
        step = SlackStep(fake.transport)
        ref = await step.find_existing("r1")
        self.assertEqual(ref.id, "1.2")
        self.assertTrue(await step.verify(ref))
        await step.compensate(ref)  # 이미 삭제된 것은 성공
        messages.clear()
        self.assertTrue(await step.is_compensated(ref))

    async def test_find_existing_never_guesses_absence(self):
        cases = [
            {"ok": True, "messages": [], "has_more": True, "response_metadata": {"next_cursor": "c"}},
            {"ok": True, "messages": [], "has_more": True},
            {"ok": True},
        ]
        for result in cases:
            with self.assertRaises(ToolError):
                await SlackStep(Fake(lambda request: result).transport).find_existing("r1")

    async def test_malformed_history_is_not_compensated(self):
        step = SlackStep(Fake(lambda request: {"ok": True}).transport)
        with self.assertRaises(ToolError):
            await step.is_compensated(ExternalRef(id="1.2"))


if __name__ == "__main__":
    unittest.main()
