import unittest
from contextlib import asynccontextmanager
from types import SimpleNamespace
from unittest.mock import patch

from fastapi import FastAPI
from fastapi.testclient import TestClient
from langchain_core.callbacks import BaseCallbackHandler
from langgraph.checkpoint.memory import MemorySaver

from business.domain.enums import ProjectStatus
from business.domain.service.workflow_service import HierarchicalExecutionResult, HierarchicalWorkflowEngine
from business.domain.state import FnbProductTeamState, PopupHeadquarterState
from business.infrastructure.langgraph import headquarter_supervisor
from business.infrastructure.langgraph.engine import LangGraphHierarchicalBusinessEngine
from business.infrastructure.langgraph.subgraphs import fnb_team
from business.presentation.routers.v1.router import router
from shared.core.exceptions import SharedException
from shared.core.exception_handlers import register_exception_handlers
from shared.infra.observability import ObservabilityManager
from wiring.business import wire_business_dependencies


class FakeLLM:
    """본부장은 기본적으로 항상 위임을 선택한다 (FINISH 가드 검증용)."""

    def __init__(self, division="fnb_product_team", spec="menu spec"):
        self.division = division
        self.spec = spec
        self.supervisor_calls = 0
        self.developer_prompts = []

    def with_structured_output(self, schema):
        def invoke(prompt):
            self.supervisor_calls += 1
            return schema(next_division=self.division, rationale="test")
        return SimpleNamespace(invoke=invoke)

    def invoke(self, prompt):
        self.developer_prompts.append(prompt)
        return SimpleNamespace(content=[
            {"type": "reasoning", "summary": []},
            {"type": "text", "text": self.spec},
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


class BusinessTest(unittest.IsolatedAsyncioTestCase):
    async def test_delegates_once_maps_state_and_finishes(self):
        llm, db = FakeLLM(), FakeDB()
        with patch.object(headquarter_supervisor, "get_llm", return_value=llm), \
             patch.object(fnb_team, "get_llm", return_value=llm), \
             patch.object(ObservabilityManager, "get_langfuse_handler", return_value=BaseCallbackHandler()), \
             self.assertLogs(level="INFO") as logs:
            engine = LangGraphHierarchicalBusinessEngine(db_manager=db)
            result = await engine.run_popup_project("biz-1", "약과 디저트 팝업")

        self.assertEqual(result.status, ProjectStatus.LAUNCH_READY)
        self.assertEqual(result.final_output, "menu spec")
        self.assertEqual(llm.supervisor_calls, 2)
        self.assertEqual(len(llm.developer_prompts), 1)
        self.assertIn("약과 디저트 팝업", llm.developer_prompts[0])
        self.assertEqual(sum("[Hierarchy]" in line for line in logs.output), 2)

    async def _run(self, llm, db):
        with patch.object(headquarter_supervisor, "get_llm", return_value=llm), \
             patch.object(fnb_team, "get_llm", return_value=llm), \
             patch.object(ObservabilityManager, "get_langfuse_handler", return_value=BaseCallbackHandler()):
            return await LangGraphHierarchicalBusinessEngine(db_manager=db).run_popup_project("biz-1", "약과")

    async def test_finish_without_spec_still_delegates_and_namespaces_thread(self):
        llm, db = FakeLLM(division="FINISH"), FakeDB()
        result = await self._run(llm, db)
        self.assertEqual(result.final_output, "menu spec")
        self.assertEqual(result.project_id, "biz-1")
        self.assertEqual(len(llm.developer_prompts), 1)
        self.assertIsNotNone(db.saver.get({"configurable": {"thread_id": "business:biz-1"}}))
        self.assertIsNone(db.saver.get({"configurable": {"thread_id": "biz-1"}}))

    async def test_empty_spec_is_502(self):
        llm = FakeLLM(spec="")
        with self.assertRaises(SharedException) as ctx:
            await self._run(llm, FakeDB())
        self.assertEqual(ctx.exception.status_code, 502)
        self.assertEqual(len(llm.developer_prompts), 1)

    def test_state_keys_are_isolated(self):
        self.assertFalse(set(FnbProductTeamState.__annotations__) & set(PopupHeadquarterState.__annotations__))
        self.assertEqual(set(fnb_team.fnb_team_app.get_input_jsonschema()["properties"]),
                         {"menu_task", "recipe_and_costing"})

    def test_engine_implements_port(self):
        self.assertIsInstance(LangGraphHierarchicalBusinessEngine(db_manager=FakeDB()), HierarchicalWorkflowEngine)

    def test_router_returns_201(self):
        app = FastAPI()
        register_exception_handlers(app)
        app.include_router(router)
        wire_business_dependencies(app)

        async def fake_run(self, project_id, project_vision):
            return HierarchicalExecutionResult(project_id, ProjectStatus.LAUNCH_READY, "spec")

        with patch.object(LangGraphHierarchicalBusinessEngine, "run_popup_project", fake_run):
            client = TestClient(app)
            res = client.post("/v1/business/projects", json={"project_id": "p1", "project_vision": "약과"})
            bad = client.post("/v1/business/projects", json={"project_id": "p", "project_vision": "약과"})
        self.assertEqual(res.status_code, 201)
        self.assertEqual(res.json()["data"]["status"], "LAUNCH_READY")
        self.assertEqual(bad.status_code, 422)


if __name__ == "__main__":
    unittest.main()
