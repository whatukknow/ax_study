import json
import os
import unittest
from unittest.mock import patch

import httpx
from fastmcp import Client, FastMCP

from tools import register_all_tools

RealAsyncClient = httpx.AsyncClient
WEBHOOK = "https://hooks.example.test/services/SECRET"
SLACK_ARGS = {
    "task_title": "테스트",
    "thread_id": "t-1",
    "metadata_fields": {"목적지": "강릉"},
    "summary_text": "가" * 500,
}


def mock_http(handler):
    """AsyncClient를 MockTransport 기반으로 바꿔 외부 호출을 막는다."""
    return patch(
        "httpx.AsyncClient",
        lambda **kwargs: RealAsyncClient(transport=httpx.MockTransport(handler), **kwargs),
    )


class ToolTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        env = patch.dict(os.environ, {"SLACK_WEBHOOK_URL": ""})
        env.start()
        self.addCleanup(env.stop)
        self.mcp = FastMCP("test")
        register_all_tools(self.mcp)

    async def call(self, name, args):
        async with Client(self.mcp) as client:
            result = await client.call_tool(name, args)
        return json.loads(result.content[0].text)

    async def test_tools_list(self):
        async with Client(self.mcp) as client:
            names = {tool.name for tool in await client.list_tools()}
        self.assertEqual(names, {"evaluate_budget", "get_weather", "send_slack_approval"})

    async def test_budget(self):
        over = await self.call("evaluate_budget", {"expenses": [{"cost": 120000}, {"cost": 60000}], "limit": 150000})
        self.assertEqual((over["total_cost"], over["remaining_budget"], over["is_exceeded"], over["item_count"]),
                         (180000, -30000, True, 2))
        within = await self.call("evaluate_budget", {"expenses": [{"cost": 100}], "limit": 100})
        self.assertFalse(within["is_exceeded"])
        empty = await self.call("evaluate_budget", {"expenses": [], "limit": 100})
        self.assertEqual((empty["total_cost"], empty["item_count"]), (0, 0))

    async def test_weather_ok(self):
        def handler(request):
            if request.url.host.startswith("geocoding"):
                return httpx.Response(200, json={"results": [{"name": "강릉시", "latitude": 37.7, "longitude": 128.9}]})
            return httpx.Response(200, json={"hourly": {"precipitation_probability": [80]}})

        with mock_http(handler):
            data = await self.call("get_weather", {"city": "Gangneung"})
        self.assertEqual(data, {"city": "강릉시", "condition": "RAIN", "rain_probability": 80.0, "is_rainy": True})

    async def test_weather_no_result(self):
        with mock_http(lambda request: httpx.Response(200, json={})):
            data = await self.call("get_weather", {"city": "Nowhere"})
        self.assertEqual(data, {"city": "Nowhere", "condition": "CLEAR", "rain_probability": 0.0, "is_rainy": False})

    async def test_weather_http_error(self):
        with mock_http(lambda request: httpx.Response(500)):
            data = await self.call("get_weather", {"city": "Seoul"})
        self.assertEqual((data["city"], data["condition"], data["is_rainy"]), ("Seoul", "CLEAR", False))
        self.assertIn("error", data)

    async def test_slack_unset(self):
        data = await self.call("send_slack_approval", SLACK_ARGS)
        self.assertFalse(data["success"])
        self.assertIn("SLACK_WEBHOOK_URL", data["message"])

    async def test_slack_ok_payload(self):
        sent = []

        def handler(request):
            sent.append(json.loads(request.content))
            return httpx.Response(200, text="ok")

        with mock_http(handler):
            data = await self.call("send_slack_approval", {**SLACK_ARGS, "webhook_url": WEBHOOK})
        self.assertEqual(data, {"success": True, "status_code": 200})
        blocks = sent[0]["blocks"]
        self.assertEqual([b["type"] for b in blocks], ["header", "section", "section", "divider", "actions"])
        self.assertIn("t-1", blocks[1]["fields"][0]["text"])
        self.assertIn("가" * 400 + "...", blocks[2]["text"]["text"])
        self.assertNotIn("가" * 401, blocks[2]["text"]["text"])
        self.assertEqual(blocks[4]["block_id"], "approval_actions")
        buttons = blocks[4]["elements"]
        self.assertEqual([b["action_id"] for b in buttons], ["approve_action", "reject_action"])
        self.assertEqual([json.loads(b["value"]) for b in buttons],
                         [{"thread_id": "t-1", "action": "APPROVE"}, {"thread_id": "t-1", "action": "REJECT"}])

    async def test_slack_exception_hides_url(self):
        def handler(request):
            raise httpx.ConnectError(f"cannot connect to {request.url}")

        with mock_http(handler):
            data = await self.call("send_slack_approval", {**SLACK_ARGS, "webhook_url": WEBHOOK})
        self.assertEqual(data, {"success": False, "error": "ConnectError"})


if __name__ == "__main__":
    unittest.main()
