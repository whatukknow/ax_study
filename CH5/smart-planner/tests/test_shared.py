import os
import runpy
import unittest
from pathlib import Path
from unittest.mock import patch

from fastapi import FastAPI
from fastapi.testclient import TestClient
from pydantic import BaseModel

from shared.core.exception_handlers import register_exception_handlers
from shared.core.exceptions import BadRequestException, NotFoundException, SharedException
from shared.core.schemas import APIResponse
from shared.infra import database, llm

CONFIG_PATH = Path(__file__).resolve().parent.parent / "src" / "shared" / "core" / "config.py"


def load_settings(env: dict[str, str]):
    """.env와 현재 환경 변수를 배제하고 config.py를 새로 평가한다."""
    with patch.dict(os.environ, env, clear=True), patch("dotenv.load_dotenv"):
        return runpy.run_path(str(CONFIG_PATH))["settings"]


class Body(BaseModel):
    name: str


def build_app() -> FastAPI:
    app = FastAPI()
    register_exception_handlers(app)

    @app.get("/shared")
    async def shared():
        raise SharedException("teapot", status_code=418, error_code="TEAPOT")

    @app.get("/bad")
    async def bad():
        raise BadRequestException("bad", errors=["x"])

    @app.get("/missing")
    async def missing():
        raise NotFoundException()

    @app.get("/boom")
    async def boom():
        raise RuntimeError("internal detail")

    @app.post("/body")
    async def body(payload: Body):
        return APIResponse.ok(data=payload.name)

    return app


class APIResponseTest(unittest.TestCase):
    def test_ok_and_fail(self):
        ok = APIResponse.ok(data={"a": 1})
        self.assertEqual((ok.success, ok.code, ok.data), (True, "OK", {"a": 1}))
        fail = APIResponse.fail("no")
        self.assertEqual((fail.success, fail.code, fail.data), (False, "BAD_REQUEST", None))


class ExceptionHandlerTest(unittest.TestCase):
    def setUp(self):
        self.client = TestClient(build_app(), raise_server_exceptions=False)

    def assert_fail(self, response, status, code):
        self.assertEqual(response.status_code, status)
        payload = response.json()
        self.assertFalse(payload["success"])
        self.assertEqual(payload["code"], code)
        return payload

    def test_business_exceptions(self):
        self.assert_fail(self.client.get("/shared"), 418, "TEAPOT")
        self.assertEqual(self.assert_fail(self.client.get("/bad"), 400, "BAD_REQUEST")["errors"], ["x"])
        self.assert_fail(self.client.get("/missing"), 404, "NOT_FOUND")

    def test_validation_error(self):
        payload = self.assert_fail(self.client.post("/body", json={}), 422, "REQUEST_VALIDATION_ERROR")
        self.assertIn("name", payload["errors"])

    def test_unhandled_error_hides_detail(self):
        payload = self.assert_fail(self.client.get("/boom"), 500, "INTERNAL_SERVER_ERROR")
        self.assertNotIn("internal detail", payload["message"])


class SettingsTest(unittest.TestCase):
    def test_defaults(self):
        s = load_settings({})
        self.assertEqual((s.LLM_PROVIDER, s.LLM_MODEL, s.REASONING_EFFORT), ("openai", "gpt-6-luna", "low"))
        self.assertEqual(s.REMOTE_MCP_SSE_URL, "http://localhost:8001/sse")
        self.assertEqual(s.LANGFUSE_BASE_URL, "https://cloud.langfuse.com")

    def test_langfuse_url_precedence(self):
        both = load_settings({"LANGFUSE_BASE_URL": "http://base", "LANGFUSE_HOST": "http://host"})
        self.assertEqual(both.LANGFUSE_BASE_URL, "http://base")
        self.assertEqual(load_settings({"LANGFUSE_HOST": "http://host"}).LANGFUSE_BASE_URL, "http://host")


class InfraTest(unittest.TestCase):
    def test_db_manager_does_not_connect_on_import(self):
        self.assertIsNone(database.db_manager.pool)
        self.assertNotIn("+psycopg", database.db_manager.db_url.split("://")[0])

    def test_get_llm_passes_reasoning_effort_only(self):
        with patch.object(llm, "init_chat_model") as init:
            llm.get_llm()
        kwargs = init.call_args.kwargs
        self.assertEqual(kwargs["reasoning_effort"], llm.settings.REASONING_EFFORT)
        self.assertNotIn("temperature", kwargs)
        self.assertNotIn("top_p", kwargs)


if __name__ == "__main__":
    unittest.main()
