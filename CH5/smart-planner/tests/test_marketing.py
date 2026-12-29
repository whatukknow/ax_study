import unittest
from contextlib import asynccontextmanager
from types import SimpleNamespace
from unittest.mock import patch

from fastapi import FastAPI
from fastapi.testclient import TestClient
from langchain_core.callbacks import BaseCallbackHandler
from langgraph.checkpoint.memory import MemorySaver

from marketing.domain.enums import CampaignStatus
from marketing.domain.service.workflow_service import SupervisorWorkflowEngine
from marketing.domain.state import merge_campaign_records
from marketing.infrastructure.langgraph import supervisor, workers
from marketing.infrastructure.langgraph.engine import LangGraphMarketingSupervisorEngine
from marketing.infrastructure.langgraph.workflow import route_marketing_step
from marketing.presentation.routers.v1.router import router
from shared.core.exceptions import SharedException
from shared.core.exception_handlers import register_exception_handlers
from shared.infra.observability import ObservabilityManager
from wiring.marketing import wire_marketing_dependencies


class FakeLLM:
    def __init__(self, routes):
        self.routes = list(routes)
        self.prompts = []

    def with_structured_output(self, schema):
        def invoke(prompt):
            next_worker = self.routes.pop(0) if len(self.routes) > 1 else self.routes[0]
            return schema(next_worker=next_worker, reasoning="test")
        return SimpleNamespace(invoke=invoke)

    def invoke(self, prompt):
        self.prompts.append(prompt)
        return SimpleNamespace(content=[
            {"type": "reasoning", "summary": []},
            {"type": "text", "text": f"result-{len(self.prompts)}"},
        ])


class FakeDB:
    def __init__(self):
        self.saver = MemorySaver()
        self.pool = SimpleNamespace(connection=self._connection)

    @asynccontextmanager
    async def _connection(self):
        yield object()

    def get_checkpointer(self, conn):
        return self.saver


class MarketingTest(unittest.IsolatedAsyncioTestCase):
    async def _run(self, routes, db=None):
        llm = FakeLLM(routes)
        with patch.object(supervisor, "get_llm", return_value=llm), \
             patch.object(workers, "get_llm", return_value=llm), \
             patch.object(ObservabilityManager, "get_langfuse_handler", return_value=BaseCallbackHandler()):
            engine = LangGraphMarketingSupervisorEngine(db_manager=db or FakeDB())
            return await engine.execute_campaign("mkt-1", "약과 팝업"), llm

    async def test_routing_order_and_history(self):
        result, llm = await self._run(["trend_researcher", "copywriter", "FINISH"])
        self.assertEqual(result.status, CampaignStatus.COMPLETED)
        self.assertEqual(result.execution_history, [
            "[성수동 트렌드 분석]:\nresult-1", "[바이럴 카피 기획]:\nresult-2"])
        self.assertEqual(result.final_output, "result-2")
        self.assertIn("result-1", llm.prompts[1])

    async def test_loop_is_cut_at_five_supervisor_turns(self):
        result, _ = await self._run(["copywriter"])
        self.assertEqual(len(result.execution_history), 4)

    async def test_checkpoint_thread_is_namespaced(self):
        db = FakeDB()
        result, _ = await self._run(["trend_researcher", "copywriter", "FINISH"], db)
        self.assertEqual(result.thread_id, "mkt-1")
        self.assertIsNotNone(db.saver.get({"configurable": {"thread_id": "marketing:mkt-1"}}))
        self.assertIsNone(db.saver.get({"configurable": {"thread_id": "mkt-1"}}))

    async def test_empty_output_is_502(self):
        with self.assertRaises(SharedException) as ctx:
            await self._run(["FINISH"])
        self.assertEqual(ctx.exception.status_code, 502)

    def test_route_and_reducer(self):
        self.assertEqual(route_marketing_step({"next_worker": "copywriter", "iteration_count": 4}), "copywriter")
        self.assertEqual(route_marketing_step({"next_worker": "copywriter", "iteration_count": 5}), "FINISH")
        self.assertEqual(merge_campaign_records(["a"], "b"), ["a", "b"])
        self.assertEqual(merge_campaign_records(["a"], ["b"]), ["a", "b"])
        self.assertEqual(merge_campaign_records(["a"], []), ["a"])

    def test_engine_implements_port(self):
        self.assertIsInstance(LangGraphMarketingSupervisorEngine(db_manager=FakeDB()), SupervisorWorkflowEngine)

    def test_router_returns_201(self):
        app = FastAPI()
        register_exception_handlers(app)
        app.include_router(router)
        wire_marketing_dependencies(app)

        async def fake_execute(self, thread_id, concept_theme):
            from marketing.domain.service.workflow_service import SupervisorExecutionResult
            return SupervisorExecutionResult(thread_id, CampaignStatus.COMPLETED, "copy", ["h"])

        with patch.object(LangGraphMarketingSupervisorEngine, "execute_campaign", fake_execute):
            client = TestClient(app)
            res = client.post("/v1/marketing/campaigns", json={"thread_id": "t1", "concept_theme": "약과"})
            bad = client.post("/v1/marketing/campaigns", json={"thread_id": "t", "concept_theme": "약과"})
        self.assertEqual(res.status_code, 201)
        self.assertEqual(res.json()["data"]["status"], "COMPLETED")
        self.assertEqual(res.json()["data"]["execution_history"], ["h"])
        self.assertEqual(bad.status_code, 422)


if __name__ == "__main__":
    unittest.main()
