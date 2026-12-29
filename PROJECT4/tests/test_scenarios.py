"""T1~T8 고정 시나리오(가짜 도구). 입력과 예상 결과는 docs/scenarios_plan.md.

실제 서비스 증빙은 아직 없다. 여기 결과는 흐름의 판단만 확인한다.
"""
import unittest
from datetime import datetime
from unittest.mock import patch

from fastapi.testclient import TestClient
from langgraph.checkpoint.memory import MemorySaver

from briefing.app import create_app
from briefing.collect.pipeline import build_briefing
from briefing.flow.audit import KST
from briefing.flow.faults import BrokenLLM, FaultyStep
from briefing.flow.service import Conflict
from briefing.ports import OutcomeUnknown, ToolError
from tests.test_flow import FEED, TOKEN, Base, fake_collect, make_briefing


class ScenarioTest(Base):
    def faulty(self, *faults):
        steps = [FaultyStep(step, set(faults)) for step in (self.sheets, self.notion, self.slack)]
        return self.make_service(steps=steps)

    def compensations(self):
        return [name for op, name in self.journal if op == "compensate"]

    async def test_t1_success(self):
        run = await self.service.start(trigger="schedule", now=datetime(2026, 12, 29, 7, 30, tzinfo=KST))
        self.assertEqual(run["event_key"], "briefing:2026-12-29")
        self.assertEqual(run["status"], "WAITING_APPROVAL")
        self.assertEqual(self.writes(), 0)
        done = await self.service.decide(run["run_id"], "APPROVE", "tester")
        self.assertEqual(done["status"], "SUCCEEDED")
        self.assertEqual(self.journal, [("execute", "sheets"), ("execute", "notion"), ("execute", "slack")])
        self.assertEqual(set(done["refs"]), {"sheets", "notion", "slack"})

    async def test_t2_reject(self):
        run = await self.service.start()
        done = await self.service.decide(run["run_id"], "REJECT", "tester")
        self.assertEqual(done["status"], "REJECTED")
        self.assertEqual(self.journal, [])

    async def test_t3_bad_llm_output(self):
        calls = []

        class Counting(BrokenLLM):
            async def ainvoke(self, messages):
                calls.append(1)
                return await super().ainvoke(messages)

        async def fetcher(url):
            return FEED

        async def collect(date):  # 실제 수집기의 스키마 검증을 통과시킨다
            return await build_briefing(date, llm=Counting(), watch_keywords=[], fetcher=fetcher)

        done = await self.make_service(collect=collect).start()
        self.assertEqual(done["status"], "FAILED")
        self.assertIn("LLM 분류 실패", done["errors"][-1])
        self.assertEqual(len(calls), 3)  # 첫 시도 + 재시도 2번
        self.assertEqual(self.journal, [])

    async def test_t4_same_event_twice(self):
        first = await self.service.start()
        again = await self.service.start()
        self.assertTrue(again["duplicate"])
        self.assertEqual(again["run_id"], first["run_id"])
        await self.service.decide(first["run_id"], "APPROVE", "tester")
        after = await self.service.start()
        self.assertEqual((after["run_id"], after["status"]), (first["run_id"], "SUCCEEDED"))
        self.assertEqual(self.writes(), 3)

    async def test_t5a_same_approval_again(self):
        done = await self.run_approved()
        again = await self.service.decide(done["run_id"], "APPROVE", "tester")
        self.assertTrue(again["duplicate"])
        with self.assertRaises(Conflict):
            await self.service.decide(done["run_id"], "REJECT", "tester")
        self.assertEqual(self.writes(), 3)

    def test_t5b_unauthorized_approval(self):
        app = create_app(collect=fake_collect, steps=[self.sheets, self.notion, self.slack],
                         checkpointer=MemorySaver(), data_dir=self.dir, schedule_time="", retry_delay=0)
        with patch.dict("os.environ", {"APPROVER_TOKEN": TOKEN}), TestClient(app) as client:
            run = client.post("/v1/runs", headers={"X-Approver-Token": TOKEN}).json()
            url = f"/v1/runs/{run['run_id']}"
            for headers in ({}, {"X-Approver-Token": "wrong"}):
                response = client.post(url + "/approval", json={"action": "APPROVE"}, headers=headers)
                self.assertEqual(response.status_code, 401)
            status = client.get(url, headers={"X-Approver-Token": TOKEN}).json()["status"]
        self.assertEqual(status, "WAITING_APPROVAL")
        self.assertEqual(self.journal, [])
        log = (self.dir / "logs" / "audit.jsonl").read_text("utf-8")
        self.assertIn("unauthorized", log)
        self.assertNotIn(TOKEN, log)

    async def test_t6a_unknown_result_is_not_resent(self):
        self.notion.errors = [OutcomeUnknown("timeout")]
        done = await self.run_approved()
        self.assertEqual(done["status"], "MANUAL_REQUIRED")
        self.assertEqual((self.notion.executes, self.slack.executes), (1, 0))
        self.assertEqual(self.compensations(), [])
        self.assertEqual([x["tool"] for x in done["manual"]["leftovers"]], ["sheets", "notion"])

    async def test_t6b_unknown_but_written_is_found(self):
        done = await self.run_approved(self.faulty("notion_timeout_after_write"))
        self.assertEqual(done["status"], "SUCCEEDED")
        self.assertEqual(self.notion.executes, 1)

    async def test_t6c_retryable_error_is_bounded(self):
        self.notion.errors = [ToolError("429", retryable=True) for _ in range(5)]
        done = await self.run_approved()
        self.assertEqual(done["status"], "COMPENSATED")
        self.assertEqual(self.notion.executes, 3)
        self.assertEqual(done["retries"]["notion"], 2)

    async def test_t7_compensation_succeeds(self):
        done = await self.run_approved(self.faulty("slack_fail"))
        self.assertEqual(done["status"], "COMPENSATED")
        self.assertEqual(self.compensations(), ["notion", "sheets"])
        self.assertEqual(self.sheets.objects[done["run_id"]], "cancelled")
        self.assertEqual(self.notion.objects[done["run_id"]], "cancelled")

    async def test_t8_compensation_fails(self):
        done = await self.run_approved(self.faulty("slack_fail", "sheets_compensate_fail"))
        self.assertEqual(done["status"], "MANUAL_REQUIRED")
        self.assertEqual(self.notion.objects[done["run_id"]], "cancelled")
        self.assertEqual(self.sheets.objects[done["run_id"]], "ok")
        self.assertEqual([x["tool"] for x in done["manual"]["leftovers"]], ["sheets"])
        self.assertIn(done["run_id"], done["manual"]["instructions"][0])
        self.assertTrue(any("slack" in e for e in done["errors"]))


del Base  # unittest가 빈 기반 클래스를 다시 수집하지 않게 한다

if __name__ == "__main__":
    unittest.main()
