"""흐름/API 단위 테스트. 외부 호출과 LLM은 전부 가짜다."""
import asyncio
import json
import os
import tempfile
import unittest
from datetime import datetime, timedelta
from pathlib import Path
from unittest.mock import patch
from urllib.parse import unquote

import httpx
from fastapi.testclient import TestClient
from langgraph.checkpoint.memory import MemorySaver

from briefing.app import create_app
from briefing.flow.audit import KST, AuditLog, mask
from briefing.flow.faults import FaultyStep, parse_faults
from briefing.flow.graph import Flow
from briefing.flow.service import Conflict, RunService, next_run, scheduler
from briefing.flow.store import Store
from briefing.collect.pipeline import build_briefing
from briefing.collect.sources import SOURCES
from briefing.models import BriefItem, Briefing, ExternalRef
from briefing.ports import OutcomeUnknown, ToolError
from briefing.tools.notion import NotionStep
from briefing.tools.sheets import SheetsStep
from briefing.tools.slack import SlackStep

TOKEN = "test-token-only-for-unittest"
# .env의 실제 설정이 테스트에 섞이지 않게 덮어쓴다.
TEST_ENV = {"APPROVER_TOKEN": TOKEN, "APPROVER_ID": "tester", "FAULT": "", "SCHEDULE_TIME": "",
            "DATABASE_URL": "", "GOOGLE_SHEET_ID": "fake-sheet", "NOTION_PARENT_PAGE_ID": "fake-page",
            "SLACK_CHANNEL_ID": "fake-channel"}


class Crash(BaseException):
    """프로세스가 꺼진 상황을 흉내 낸다(except Exception에 잡히지 않는다)."""


def make_briefing(date: str, count: int = 1) -> Briefing:
    item = BriefItem(category="MACRO", sector="통화정책", headline="가상 기사 <b>", summary="가상 요약",
                     evidence="SINGLE", sources=["https://example.com/a"], article_ids=["a1"])
    return Briefing(date=date, items=[item] * count, collected=count)


async def fake_collect(date: str) -> Briefing:
    return make_briefing(date)


class FakeStep:
    """메모리 안의 가짜 외부 서비스."""

    def __init__(self, name: str, journal: list):
        self.name, self.journal = name, journal
        self.objects: dict[str, str] = {}      # run_id -> "ok" | "partial" | "cancelled"
        self.errors: list = []                 # execute가 차례로 던질 예외
        self.write_on_error = ""               # 예외 전에 남길 상태("ok" 또는 "partial")
        self.verify_result = None              # None이면 실제 상태대로
        self.compensate_error = None

    @property
    def executes(self) -> int:
        return self.journal.count(("execute", self.name))

    def _ref(self, run_id: str) -> ExternalRef:
        return ExternalRef(id=run_id, url=f"https://fake.test/{self.name}/{run_id}")

    async def find_existing(self, run_id):
        return self._ref(run_id) if self.objects.get(run_id) in ("ok", "partial") else None

    async def execute(self, run_id, briefing, refs):
        self.journal.append(("execute", self.name))
        if self.errors:
            error = self.errors.pop(0)
            if self.write_on_error:
                self.objects[run_id] = self.write_on_error
            raise error
        self.objects[run_id] = "ok"
        return self._ref(run_id)

    async def verify(self, ref):
        if isinstance(self.verify_result, Exception):
            raise self.verify_result
        if self.verify_result is not None:
            return self.verify_result
        return self.objects.get(ref.id) == "ok"

    async def compensate(self, ref):
        self.journal.append(("compensate", self.name))
        if self.compensate_error:
            raise self.compensate_error
        self.objects[ref.id] = "cancelled"

    async def is_compensated(self, ref):
        return self.objects.get(ref.id) == "cancelled"


FEED = ("<rss><channel><item><title>가상 기준금리 결정</title><link>https://example.com/1</link>"
        "<description>가상 요약</description></item></channel></rss>").encode()


class OneGroupLLM:
    """받은 기사 전부를 한 묶음으로 분류한다."""

    def with_structured_output(self, schema):
        return self

    async def ainvoke(self, messages):
        ids = [a["id"] for a in json.loads(messages[1][1].split("\n", 1)[1])]
        return {"groups": [{"article_ids": ids, "decision": "MACRO", "sector": "통화정책",
                            "headline": "가상 기준금리 결정", "summary": "가상 요약", "market_note": "",
                            "importance": 3, "reason": "시험"}]}


class FakeServer:
    """Sheets, Notion, Slack HTTP API의 최소 흉내."""

    def __init__(self):
        self.rows, self.pages, self.messages = [], {}, []
        self.articles, self.has_articles_tab = [], False
        self.fail_articles = False
        self.lose_slack_response = False

    def handle(self, request: httpx.Request) -> httpx.Response:
        host, path, method = request.url.host, unquote(request.url.path), request.method
        body = json.loads(request.content) if request.content else {}
        ok = lambda data: httpx.Response(200, json=data)
        if host == "sheets.googleapis.com":
            if path.endswith("values:batchUpdate"):
                for change in body["data"]:
                    self.articles[int(change["range"].rsplit("!C", 1)[1]) - 1][2] = change["values"][0][0]
                return ok({})
            if path.endswith(":batchUpdate"):
                self.has_articles_tab = True
                return ok({})
            if "/values/" not in path:  # 탭 목록
                titles = ["ledger"] + (["articles"] if self.has_articles_tab else [])
                return ok({"sheets": [{"properties": {"title": t}} for t in titles]})
            table = self.articles if "'articles'" in path else self.rows
            if method == "POST":
                if table is self.articles and len(self.articles) and self.fail_articles:
                    return httpx.Response(400, json={"error": {"message": "quota"}})
                table.extend(body["values"])
            elif method == "PUT":
                number = int(path.rsplit("!C", 1)[1].split(":")[0])
                table[number - 1][2] = body["values"][0][0]
            return ok({"values": table})
        if host == "api.notion.com":
            parts = path.split("/")[2:]
            if method == "POST":
                page_id = f"page{len(self.pages) + 1}"
                title = body["properties"]["title"]["title"][0]["text"]["content"]
                self.pages[page_id] = {"id": page_id, "title": title, "url": f"https://notion.test/{page_id}",
                                       "in_trash": False, "blocks": body["children"]}
                return ok(self.pages[page_id])
            if parts[0] == "pages":
                if method == "PATCH":
                    self.pages[parts[1]]["in_trash"] = body["in_trash"]
                return ok(self.pages[parts[1]])
            if method == "PATCH":
                self.pages[parts[1]]["blocks"] += body["children"]
                return ok({})
            if parts[1] == "parent":
                children = [{"id": p["id"], "type": "child_page", "child_page": {"title": p["title"]}}
                            for p in self.pages.values() if not p["in_trash"]]
            else:
                children = [{"type": b["type"], "paragraph": {"rich_text": [
                    {"plain_text": t["text"]["content"]} for t in b[b["type"]]["rich_text"]]}}
                    for b in self.pages[parts[1]]["blocks"]]
            return ok({"results": children, "has_more": False})
        if path.endswith("chat.postMessage"):
            self.messages.append({"ts": "1.1", "bot_id": "B1", "text": body["text"]})
            if self.lose_slack_response:
                raise httpx.ReadTimeout("lost")
            return ok({"ok": True, "ts": "1.1"})
        if path.endswith("chat.delete"):
            self.messages = [m for m in self.messages if m["ts"] != body["ts"]]
            return ok({"ok": True})
        return ok({"ok": True, "messages": self.messages})


class Base(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.dir = Path(folder.name)
        env = patch.dict(os.environ, TEST_ENV)
        env.start()
        self.addCleanup(env.stop)
        self.journal = []
        self.sheets, self.notion, self.slack = (FakeStep(n, self.journal) for n in ("sheets", "notion", "slack"))
        self.saver = MemorySaver()
        self.service = self.make_service()

    def make_service(self, collect=fake_collect, steps=None, saver=None) -> RunService:
        flow = Flow(collect, steps or [self.sheets, self.notion, self.slack], Store(self.dir / "b.db"),
                    AuditLog(self.dir / "audit.jsonl"), retry_delay=0)
        return RunService(flow, saver or self.saver)

    async def run_approved(self, service=None):
        service = service or self.service
        run = await service.start()
        return await service.decide(run["run_id"], "APPROVE", "tester")

    def writes(self) -> int:
        return len([entry for entry in self.journal if entry[0] == "execute"])

    def audit_records(self) -> list[dict]:
        return [json.loads(line) for line in (self.dir / "audit.jsonl").read_text("utf-8").splitlines()]


class FlowTest(Base):
    async def test_zero_items_fails_without_writes(self):
        async def empty(date):
            return make_briefing(date, 0)
        run = await self.make_service(collect=empty).start()
        self.assertEqual(run["status"], "FAILED")
        self.assertEqual(self.writes(), 0)

    async def test_partial_object_is_cleaned_then_rewritten(self):
        self.notion.errors, self.notion.write_on_error = [OutcomeUnknown("x")], "partial"
        done = await self.run_approved()
        self.assertEqual(done["status"], "SUCCEEDED")
        self.assertIn(("compensate", "notion"), self.journal)
        self.assertEqual(self.notion.executes, 2)

    async def test_partial_cleanup_failure_is_manual(self):
        self.notion.errors, self.notion.write_on_error = [OutcomeUnknown("x")], "partial"
        self.notion.compensate_error = ToolError("cannot")
        done = await self.run_approved()
        self.assertEqual(done["status"], "MANUAL_REQUIRED")
        self.assertEqual(self.notion.executes, 1)
        self.assertEqual(self.slack.executes, 0)

    async def test_verify_false_compensates_all(self):
        self.slack.verify_result = False
        done = await self.run_approved()
        self.assertEqual(done["status"], "COMPENSATED")
        self.assertEqual([n for op, n in self.journal if op == "compensate"], ["slack", "notion", "sheets"])
        transition = next(r for r in self.audit_records()
                          if r.get("transition") == "EXECUTING->COMPENSATING")
        self.assertEqual(transition["error"], "slack 결과 확인 실패")

    async def test_verify_query_error_is_manual_and_keeps_objects(self):
        self.sheets.verify_result = ToolError("down", retryable=True)
        done = await self.run_approved()
        self.assertEqual(done["status"], "MANUAL_REQUIRED")
        self.assertEqual(self.sheets.objects[done["run_id"]], "ok")

    async def test_first_step_failure_is_failed(self):
        self.sheets.errors = [ToolError("denied")]
        done = await self.run_approved()
        self.assertEqual(done["status"], "FAILED")
        self.assertEqual(self.writes(), 1)

    async def test_crash_after_write_recovers_without_duplicate(self):
        self.notion.errors, self.notion.write_on_error = [Crash()], "ok"
        run = await self.service.start()
        with self.assertRaises(BaseException):
            await self.service.decide(run["run_id"], "APPROVE", "tester")
        restarted = self.make_service()
        await restarted.recover()
        self.assertEqual((await restarted.view(run["run_id"]))["status"], "SUCCEEDED")
        self.assertEqual((self.sheets.executes, self.notion.executes, self.slack.executes), (1, 1, 1))

    async def test_crash_with_invisible_write_is_manual(self):
        self.notion.errors = [Crash()]
        run = await self.service.start()
        with self.assertRaises(BaseException):
            await self.service.decide(run["run_id"], "APPROVE", "tester")
        restarted = self.make_service()
        await restarted.recover()
        self.assertEqual((await restarted.view(run["run_id"]))["status"], "MANUAL_REQUIRED")
        self.assertEqual(self.notion.executes, 1)

    async def test_saved_approval_is_resumed_after_restart(self):
        run = await self.service.start()
        self.service.store.claim_approval(run["run_id"], "APPROVE", "tester", "")
        restarted = self.make_service()
        await restarted.recover()
        self.assertEqual((await restarted.view(run["run_id"]))["status"], "SUCCEEDED")

    async def test_lost_memory_checkpoint_is_failed(self):
        run = await self.service.start()
        restarted = self.make_service(saver=MemorySaver())
        self.assertEqual((await restarted.view(run["run_id"]))["status"], "FAILED")
        with self.assertRaises(Conflict):
            await restarted.decide(run["run_id"], "APPROVE", "tester")
        self.assertEqual(self.writes(), 0)

    async def test_concurrent_approvals_execute_once(self):
        run = await self.service.start()
        results = await asyncio.gather(
            self.service.decide(run["run_id"], "APPROVE", "tester"),
            self.service.decide(run["run_id"], "REJECT", "tester"), return_exceptions=True)
        self.assertEqual(sum(isinstance(r, Conflict) for r in results), 1)
        self.assertEqual(self.writes(), 3)

    async def test_audit_has_fields_and_no_secret(self):
        self.sheets.errors = [ToolError(f"bad {TOKEN} xoxb-1234567890-abc")]
        done = await self.run_approved()
        text = (self.dir / "audit.jsonl").read_text("utf-8")
        self.assertNotIn(TOKEN, text)
        self.assertNotIn("xoxb-1234567890", text)
        self.assertNotIn(TOKEN, json.dumps(done))
        self.assertIn("WAITING_APPROVAL->EXECUTING", text)
        self.assertTrue(any(r.get("approver") == "tester" for r in self.audit_records()))


class RecoveryAndScheduleTest(Base):
    async def test_recover_uses_checkpoint_not_stored_status(self):
        # 노드가 status를 저장한 뒤 체크포인트 저장 전에 꺼진 경우
        run = await self.service.start()
        self.service.store.claim_approval(run["run_id"], "APPROVE", "tester", "")
        self.service.store.set_status(run["run_id"], "SUCCEEDED")
        restarted = self.make_service()
        await restarted.recover()
        self.assertEqual((await restarted.view(run["run_id"]))["status"], "SUCCEEDED")
        self.assertEqual(self.writes(), 3)

    async def test_write_claimed_by_another_process_is_not_sent_again(self):
        run = await self.service.start()
        self.assertTrue(self.service.store.set_intent(run["run_id"], "sheets"))
        self.assertFalse(self.service.store.set_intent(run["run_id"], "sheets"))
        # 조회 직후 다른 프로세스가 먼저 표시를 남긴 상황
        with patch.object(self.service.store, "has_intent", return_value=False):
            done = await self.service.decide(run["run_id"], "APPROVE", "tester")
        self.assertEqual(done["status"], "MANUAL_REQUIRED")
        self.assertEqual(self.writes(), 0)

    async def run_scheduler(self, first: datetime) -> list:
        started = []

        async def start(**kwargs):
            started.append(kwargs)

        later = datetime.now(KST) + timedelta(days=1)
        with patch.object(self.service, "start", start), patch(
                "briefing.flow.service.next_run", side_effect=[first, later]):
            task = asyncio.create_task(scheduler(self.service, "07:30"))
            await asyncio.sleep(0.05)
            task.cancel()
        return started

    async def test_scheduler_runs_due_time_once(self):
        due = datetime.now(KST) - timedelta(seconds=5)
        self.assertEqual(await self.run_scheduler(due), [{"trigger": "schedule", "now": due}])

    async def test_scheduler_skips_occurrence_missed_during_sleep(self):
        self.assertEqual(await self.run_scheduler(datetime.now(KST) - timedelta(days=2)), [])
        self.assertIn("missed", [r.get("operation") for r in self.audit_records()])

    async def test_all_feeds_failed_publishes_nothing(self):
        async def fetcher(url):
            raise OSError("down")

        async def collect(date):
            return await build_briefing(date, llm=None, watch_keywords=[], fetcher=fetcher)

        run = await self.make_service(collect=collect).start()
        self.assertEqual(run["status"], "FAILED")
        self.assertIn(f"{len(SOURCES)}곳", run["errors"][-1])
        self.assertEqual(self.writes(), 0)

    async def test_audit_masks_nested_values_and_targets(self):
        self.service.flow.targets = {"sheets": "Google Sheets 1AbCdEfGhIjKlMnOp / 탭 ledger"}
        await self.run_approved()
        self.service.audit.write("x", source_errors=["xoxb-1234567890-abc"])
        text = (self.dir / "audit.jsonl").read_text("utf-8")
        self.assertIn("1AbC***", text)
        self.assertNotIn("1AbCdEfGhIjKlMnOp", text)
        self.assertNotIn("xoxb-1234567890", text)


class RealAdapterTest(Base):
    """실제 수집기와 실제 도구 어댑터를 연결한다. HTTP만 가짜 서버가 받는다."""

    def setUp(self):
        super().setUp()
        env = patch.dict(os.environ, {"GOOGLE_SHEET_ID": "sheet1", "GOOGLE_SHEET_TAB": "ledger",
                                      "NOTION_TOKEN": "ntn_fake", "NOTION_PARENT_PAGE_ID": "parent",
                                      "SLACK_BOT_TOKEN": "xoxb-fake", "SLACK_CHANNEL_ID": "C1"})
        env.start()
        self.addCleanup(env.stop)
        self.server = FakeServer()

    def real_service(self, faults=()):
        transport = httpx.MockTransport(self.server.handle)
        sheets = SheetsStep(transport)
        sheets._token, sheets._token_expires = "fake", float("inf")  # 서비스 계정 로그인은 생략
        steps = [sheets, NotionStep(transport), SlackStep(transport)]
        if faults:
            steps = [FaultyStep(step, set(faults)) for step in steps]

        async def fetcher(url):
            return FEED

        async def collect(date):
            return await build_briefing(date, llm=OneGroupLLM(), watch_keywords=["금리"], fetcher=fetcher)

        return self.make_service(collect=collect, steps=steps)

    async def test_success_creates_one_object_each(self):
        done = await self.run_approved(self.real_service())
        self.assertEqual(done["status"], "SUCCEEDED", done["errors"])
        self.assertEqual((len(self.server.rows), len(self.server.pages), len(self.server.messages)), (1, 1, 1))
        self.assertEqual(self.server.rows[0][2], "RECORDED")
        header, *articles = self.server.articles
        self.assertEqual(header[3:6], ["section", "sector", "headline"])
        self.assertEqual(len(articles), self.server.rows[0][3])
        self.assertTrue(all(row[2] == "RECORDED" and row[5] and row[6] and row[10] for row in articles))

    async def test_slack_failure_compensates_real_adapters(self):
        done = await self.run_approved(self.real_service(["slack_fail"]))
        self.assertEqual(done["status"], "COMPENSATED", done["errors"])
        self.assertEqual(self.server.rows[0][2], "CANCELLED")
        self.assertEqual({row[2] for row in self.server.articles[1:]}, {"CANCELLED"})
        self.assertTrue(all(page["in_trash"] for page in self.server.pages.values()))
        self.assertEqual(self.server.messages, [])

    async def test_failed_article_rows_never_leave_an_active_ledger_row(self):
        self.server.fail_articles = True
        done = await self.run_approved(self.real_service())
        self.assertNotEqual(done["status"], "SUCCEEDED")
        self.assertEqual([row[2] for row in self.server.rows], ["CANCELLED"] * len(self.server.rows))
        self.assertEqual((self.server.pages, self.server.messages), ({}, []))

    async def test_lost_slack_response_is_found_by_marker(self):
        self.server.lose_slack_response = True
        done = await self.run_approved(self.real_service())
        self.assertEqual(done["status"], "SUCCEEDED", done["errors"])
        self.assertEqual(len(self.server.messages), 1)


class HelperTest(unittest.TestCase):
    def test_next_run(self):
        before = datetime(2026, 12, 29, 7, 0, tzinfo=KST)
        self.assertEqual(next_run(before, "07:30").day, 29)
        self.assertEqual(next_run(before.replace(minute=30), "07:30").day, 30)

    def test_mask_database_url(self):
        self.assertNotIn("secretpw", mask("postgresql://user:secretpw@localhost/db"))

    def test_unknown_fault_name_is_rejected(self):
        with self.assertRaises(ValueError):
            parse_faults("slak_fail")


class ApiTest(Base):
    def client(self):
        app = create_app(collect=fake_collect, steps=[self.sheets, self.notion, self.slack],
                         checkpointer=MemorySaver(), data_dir=self.dir, schedule_time="", retry_delay=0)
        return TestClient(app)

    def test_api_flow_and_auth(self):
        good = {"X-Approver-Token": TOKEN}
        with self.client() as client:
            self.assertEqual(client.post("/v1/runs").status_code, 401)
            run = client.post("/v1/runs", headers=good).json()
            url = f"/v1/runs/{run['run_id']}"
            self.assertEqual(run["status"], "WAITING_APPROVAL")
            self.assertEqual([p["tool"] for p in run["plan"]], ["sheets", "notion", "slack"])
            self.assertEqual(client.get(url).status_code, 401)
            body = {"action": "APPROVE", "approver_id": "boss"}
            self.assertEqual(client.post(url + "/approval", json=body, headers=good).status_code, 422)
            done = client.post(url + "/approval", json={"action": "APPROVE"}, headers=good).json()
            self.assertEqual(done["status"], "SUCCEEDED")
            self.assertEqual(done["approval"]["approver_id"], "tester")
            self.assertEqual(client.get("/v1/runs/none", headers=good).status_code, 404)
            log = (self.dir / "logs" / "audit.jsonl").read_text("utf-8")
            self.assertIn('"node": "input"', log)
            self.assertNotIn("boss", log)
            page = client.get("/review")
            self.assertNotIn("innerHTML", page.text)
            self.assertNotIn(TOKEN, page.text)
            self.assertNotIn("__CSS__", page.text)
            self.assertNotIn("__JS__", page.text)
            self.assertEqual(client.get("/v1/runs").status_code, 401)
            listed = client.get("/v1/runs", headers=good).json()
            self.assertEqual(listed[0]["status"], "SUCCEEDED")
            self.assertEqual(set(listed[0]), {"run_id", "event_key", "status", "created_at"})

    def test_bad_llm_fault_goes_through_real_collector(self):
        async def fetcher(url):
            return FEED

        app = create_app(steps=[self.sheets, self.notion, self.slack], checkpointer=MemorySaver(),
                         data_dir=self.dir, schedule_time="", retry_delay=0)
        with patch.dict(os.environ, {"FAULT": "bad_llm"}), patch(
                "briefing.collect.pipeline.fetch", fetcher), TestClient(app) as client:
            run = client.post("/v1/runs", headers={"X-Approver-Token": TOKEN}).json()
        self.assertEqual(run["status"], "FAILED")
        self.assertIn("LLM 분류 실패", run["errors"][-1])
        self.assertEqual(self.writes(), 0)

    def test_unset_token_refuses(self):
        with patch.dict(os.environ, {"APPROVER_TOKEN": ""}), self.client() as client:
            self.assertEqual(client.post("/v1/runs", headers={"X-Approver-Token": ""}).status_code, 503)


if __name__ == "__main__":
    unittest.main()
