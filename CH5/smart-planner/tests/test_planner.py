"""Planner 도메인 오프라인 테스트: 실제 그래프 + 가짜 LLM/MCP/체크포인터(메모리)."""
import json
import unittest
from contextlib import asynccontextmanager
from types import SimpleNamespace
from unittest.mock import patch

from fastapi import FastAPI
from fastapi.testclient import TestClient
from langchain_core.callbacks import BaseCallbackHandler
from langchain_core.messages import AIMessage
from langgraph.checkpoint.memory import MemorySaver

from planner.application.service import PlannerApplicationService
from planner.domain.enums import ApprovalAction, PlanStatus
from planner.domain.plan import ApprovalDecision
from planner.domain.service.notification_service import NotificationDomainService
from planner.domain.service.workflow_service import PlannerWorkflowEngine
from planner.domain.state import merge_feedback
from planner.infrastructure.langgraph import engine as engine_module
from planner.infrastructure.langgraph import nodes, tools
from planner.infrastructure.langgraph.engine import LangGraphPlannerEngine, _extract_text_content
from planner.infrastructure.slack import slack_sse_adapter
from planner.presentation.dependencies import provide_planner_service
from planner.presentation.routers.v1.router import router
from planner.presentation.routers.v1.slack_router import router as slack_router
from shared.core.exception_handlers import register_exception_handlers
from shared.core.exceptions import BadRequestException


class FakeLLM:
    """script에 남은 응답을 차례로 반환하고, 다 쓰면 번호 붙은 일정을 반환한다."""

    def __init__(self):
        self.script: list[AIMessage] = []
        self.calls: list[list] = []

    def bind_tools(self, _tools):
        return self

    def invoke(self, messages):
        self.calls.append(messages)
        if self.script:
            return self.script.pop(0)
        return AIMessage(content=f"일정안 {len(self.calls)}")


class FakeMCP:
    def __init__(self, result: dict):
        self.result = result
        self.calls: list[tuple[str, dict]] = []

    @asynccontextmanager
    async def connect_sse(self, _url):
        yield self

    async def call_tool(self, name, arguments):
        self.calls.append((name, arguments))
        return SimpleNamespace(content=[SimpleNamespace(text=json.dumps(self.result))])


class FakeDB:
    def __init__(self):
        self.saver = MemorySaver()
        self.pool = self

    @asynccontextmanager
    async def connection(self):
        yield None

    def get_checkpointer(self, _conn):
        return self.saver


class FakeNotifier:
    def __init__(self):
        self.sent: list[dict] = []

    async def send_approval_request(self, **kwargs):
        self.sent.append(kwargs)
        return True


def weather_call() -> AIMessage:
    return AIMessage(content="", tool_calls=[{"name": "get_weather_mcp_tool", "args": {"city": "Seoul"}, "id": "c1"}])


def decide(action: str, comment: str | None = None, budget: float | None = None) -> ApprovalDecision:
    return ApprovalDecision(action=ApprovalAction(action), comment=comment, override_budget=budget)


def make_env(case: unittest.TestCase):
    llm = FakeLLM()
    mcp = FakeMCP({"is_rainy": False})
    for target, name, value in (
        (nodes, "get_llm", lambda: llm),
        (tools, "RemoteMCPSessionFactory", mcp),
        (engine_module.ObservabilityManager, "get_langfuse_handler", lambda: BaseCallbackHandler()),
    ):
        patcher = patch.object(target, name, value)
        patcher.start()
        case.addCleanup(patcher.stop)
    engine = LangGraphPlannerEngine(db_manager=FakeDB())
    notifier = FakeNotifier()
    return llm, mcp, engine, notifier, PlannerApplicationService(engine, notifier)


class GraphTest(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.llm, self.mcp, self.engine, self.notifier, self.service = make_env(self)

    async def create(self, budget: float = 250000, thread: str = "t1"):
        return await self.service.create_initial_plan(thread, "Seoul", budget, "당일치기")

    async def test_protocols(self):
        self.assertIsInstance(self.engine, PlannerWorkflowEngine)
        self.assertIsInstance(self.notifier, NotificationDomainService)

    async def test_high_budget_interrupts_and_notifies(self):
        res = await self.create()
        self.assertEqual((res.status, res.is_interrupted), (PlanStatus.WAITING_APPROVAL, True))
        self.assertEqual(res.interrupt_payload["task"], "PLAN_APPROVAL_REQUIRED")
        self.assertEqual(res.interrupt_payload["current_plan"], "일정안 1")
        self.assertEqual(len(self.notifier.sent), 1)

    async def test_low_budget_clear_weather_auto_confirms(self):
        self.llm.script = [weather_call()]
        res = await self.create(budget=100000)
        self.assertEqual((res.status, res.is_interrupted), (PlanStatus.CONFIRMED, False))
        self.assertEqual(self.notifier.sent, [])
        self.assertEqual(self.mcp.calls, [("get_weather", {"city": "Seoul"})])

    async def test_rain_tool_result_forces_review(self):
        self.mcp.result = {"is_rainy": True}
        self.llm.script = [weather_call()]
        res = await self.create(budget=100000)
        self.assertEqual(res.status, PlanStatus.WAITING_APPROVAL)

    async def test_tool_failures_become_tool_messages(self):
        @asynccontextmanager
        async def down(_url):
            raise ConnectionError("mcp down")
            yield

        @asynccontextmanager
        async def not_json(_url):
            async def call_tool(name, arguments):
                return SimpleNamespace(content=[SimpleNamespace(text="Error executing tool")])

            yield SimpleNamespace(call_tool=call_tool)

        for thread, connect in (("down", down), ("bad", not_json)):
            with self.subTest(thread=thread), patch.object(self.mcp, "connect_sse", connect):
                self.llm.script = [weather_call()]
                res = await self.create(thread=thread)
                self.assertTrue(res.is_interrupted)
                tool_msg = self.llm.calls[-1][-1]
                self.assertEqual((tool_msg.tool_call_id, tool_msg.status), ("c1", "error"))

    async def test_approve(self):
        await self.create()
        res = await self.service.resume_hitl_approval("t1", decide("APPROVE"))
        self.assertEqual((res.status, res.is_interrupted), (PlanStatus.CONFIRMED, False))
        self.assertIn("승인 완료", res.plan_content)

    async def test_reject_is_draft(self):
        await self.create()
        res = await self.service.resume_hitl_approval("t1", decide("REJECT"))
        self.assertEqual((res.status, res.is_interrupted), (PlanStatus.DRAFT, False))
        self.assertEqual(len(self.notifier.sent), 1)

    async def test_modify_with_lower_budget_reinterrupts_and_renotifies(self):
        self.llm.script = [weather_call()]
        await self.create()
        res = await self.service.resume_hitl_approval("t1", decide("MODIFY", "더 저렴하게", 100000))
        self.assertEqual((res.status, res.is_interrupted), (PlanStatus.WAITING_APPROVAL, True))
        self.assertEqual(self.notifier.sent[-1]["max_budget"], 100000)
        self.assertEqual(self.notifier.sent[-1]["plan_summary"], res.plan_content)
        self.assertIn("더 저렴하게", self.llm.calls[-1][0].content)
        self.assertIn("현재 가용 예산: 100,000원", self.llm.calls[-1][0].content)

    async def test_modify_limit_is_counted_by_comments(self):
        await self.create()
        for i in range(3):
            res = await self.service.resume_hitl_approval("t1", decide("MODIFY", f"수정 {i}"))
            self.assertTrue(res.is_interrupted)
        res = await self.service.resume_hitl_approval("t1", decide("MODIFY", "네 번째"))
        self.assertEqual((res.status, res.is_interrupted), (PlanStatus.DRAFT, False))

    async def test_modify_without_comment_is_rejected_and_keeps_waiting(self):
        await self.create()
        for comment in (None, "  "):
            with self.assertRaises(BadRequestException):
                await self.service.resume_hitl_approval("t1", decide("MODIFY", comment))
        res = await self.service.resume_hitl_approval("t1", decide("APPROVE"))
        self.assertEqual(res.status, PlanStatus.CONFIRMED)

    async def test_resume_when_not_waiting(self):
        with self.assertRaises(BadRequestException):
            await self.service.resume_hitl_approval("unknown", decide("APPROVE"))
        await self.create()
        await self.service.resume_hitl_approval("t1", decide("APPROVE"))
        with self.assertRaises(BadRequestException):
            await self.service.resume_hitl_approval("t1", decide("APPROVE"))

    async def test_rollback_insufficient_history(self):
        with self.assertRaises(BadRequestException):
            await self.service.rollback_and_fork("unknown", 1, "x")
        await self.create()
        with self.assertRaises(BadRequestException):
            await self.service.rollback_and_fork("t1", 50, "x")

    async def test_rollback_rejects_initial_and_unanswered_tool_call_checkpoints(self):
        # 스냅샷(최신순): 대기, tools 후, tool_calls 직후, 입력 직후, 빈 초기 상태
        self.llm.script = [weather_call()]
        await self.create()
        for steps_back in (2, 4):
            with self.assertRaises(BadRequestException, msg=f"steps_back={steps_back}"):
                await self.service.rollback_and_fork("t1", steps_back, "x")

    async def test_rollback_without_review_is_rolled_back(self):
        await self.create(budget=100000)
        res = await self.service.rollback_and_fork("t1", 1, "실내 위주로")
        self.assertEqual((res.status, res.is_interrupted), (PlanStatus.ROLLED_BACK, False))
        self.assertEqual(res.plan_content, "일정안 2")
        self.assertIn("restored_checkpoint_id", res.interrupt_payload)
        self.assertEqual(self.llm.calls[-1][-1].content, "실내 위주로")

    async def test_rollback_that_interrupts_again_is_waiting_and_resumable(self):
        await self.create()
        await self.service.resume_hitl_approval("t1", decide("APPROVE"))
        res = await self.service.rollback_and_fork("t1", 1, "실내 위주로")
        self.assertEqual((res.status, res.is_interrupted), (PlanStatus.WAITING_APPROVAL, True))
        self.assertEqual(len(self.notifier.sent), 1)  # 롤백은 알림을 추가하지 않는다
        res = await self.service.resume_hitl_approval("t1", decide("APPROVE"))
        self.assertEqual(res.status, PlanStatus.CONFIRMED)


class HelperTest(unittest.IsolatedAsyncioTestCase):
    def test_extract_text_and_reducer(self):
        content = [{"type": "reasoning"}, {"type": "text", "text": "a"}, "b"]
        self.assertEqual(_extract_text_content(content), "a\nb")
        self.assertEqual(merge_feedback(["a"], "b"), ["a", "b"])
        self.assertEqual(merge_feedback(["a"], []), ["a"])

    async def test_slack_adapter(self):
        mcp = FakeMCP({"success": True})
        with patch.object(slack_sse_adapter, "RemoteMCPSessionFactory", mcp):
            adapter = slack_sse_adapter.SlackSSEMCPNotificationAdapter()
            self.assertTrue(await adapter.send_approval_request("t1", "Seoul", 250000, "요약"))
        name, args = mcp.calls[0]
        self.assertEqual(name, "send_slack_approval")
        self.assertEqual(args["metadata_fields"], {"여행 도시": "Seoul", "가용 예산": "250,000원"})

    async def test_slack_adapter_logs_failure_payload(self):
        mcp = FakeMCP({"success": False, "message": "no webhook"})
        with patch.object(slack_sse_adapter, "RemoteMCPSessionFactory", mcp):
            adapter = slack_sse_adapter.SlackSSEMCPNotificationAdapter()
            with self.assertLogs(slack_sse_adapter.logger, "WARNING") as logs:
                self.assertFalse(await adapter.send_approval_request("t1", "Seoul", 250000, "요약"))
        self.assertIn("no webhook", logs.output[0])


class RouterTest(unittest.TestCase):
    def setUp(self):
        *_, self.notifier, service = make_env(self)
        app = FastAPI()
        register_exception_handlers(app)
        app.include_router(router)
        app.include_router(slack_router)
        app.dependency_overrides[provide_planner_service] = lambda: service
        self.client = TestClient(app)

    def create(self):
        return self.client.post("/v1/planner/plans", json={"thread_id": "t1", "city": "Seoul", "prompt": "p"})

    def slack(self, payload: str):
        return self.client.post("/v1/slack/interactions", data={"payload": payload})

    def payload(self, value) -> str:
        return json.dumps({"user": {"name": "kim"}, "actions": [{"value": json.dumps(value)}]})

    def test_create_201_then_slack_approve(self):
        res = self.create()
        self.assertEqual(res.status_code, 201)
        self.assertEqual(res.json()["data"]["status"], "WAITING_APPROVAL")
        res = self.slack(self.payload({"thread_id": "t1", "action": "approve".upper()}))
        self.assertEqual(res.status_code, 200)
        self.assertIn("CONFIRMED", res.json()["text"])

    def test_not_waiting_approval_returns_api_fail(self):
        res = self.client.post("/v1/planner/plans/none/approval", json={"action": "APPROVE"})
        self.assertEqual(res.status_code, 400)
        self.assertFalse(res.json()["success"])

    def test_rollback_endpoint(self):
        self.create()
        res = self.client.post("/v1/planner/plans/t1/rollback", json={"override_instruction": "x"})
        self.assertEqual(res.status_code, 200)
        self.assertEqual(set(res.json()["data"]), {"thread_id", "status", "forked_plan", "metadata"})

    def test_slack_payload_errors(self):
        self.assertEqual(self.slack('{"actions": []}').json(), {"status": "ignored"})
        bad = [
            "not json",
            "[]",
            '{"actions": [1]}',
            '{"actions": {"a": 1}}',
            '{"actions": [{"value": "oops"}]}',
            '{"actions": [{}]}',
            self.payload([1]),
            self.payload({"action": "APPROVE"}),
            self.payload({"thread_id": "t1", "action": "DELETE"}),
        ]
        for body in bad:
            with self.subTest(body=body):
                res = self.slack(body)
                self.assertEqual(res.status_code, 400)
                self.assertFalse(res.json()["success"])


if __name__ == "__main__":
    unittest.main()
