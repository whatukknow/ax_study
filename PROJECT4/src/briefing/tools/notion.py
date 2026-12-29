"""Notion 보고서 페이지. 제목의 [run_id]로 다시 찾는다. 보상은 휴지통으로 이동."""
from urllib.parse import quote

import httpx

from briefing.models import Briefing, ExternalRef
from briefing.ports import OutcomeUnknown, ToolError
from briefing.tools.base import read_json, require, require_token, send
from briefing.tools.notion_blocks import END_MARKER, build_blocks, split_batches

API = "https://api.notion.com/v1"
VERSION = "2026-12-01"
MAX_LIST_PAGES = 100  # 한 번에 100개씩


class NotionStep:
    name = "notion"

    def __init__(self, transport: httpx.AsyncBaseTransport | None = None):
        self._transport = transport

    async def find_existing(self, run_id: str) -> ExternalRef | None:
        """상위 페이지의 하위 페이지 목록에서 찾는다.

        작성이 중간에 끊긴 페이지는 완성본으로 돌려주지도, 없다고 하지도 않는다(ToolError).
        """
        parent = require("NOTION_PARENT_PAGE_ID")
        partial = False
        async for child in self._children(parent):
            if child.get("type") != "child_page" or child.get("in_trash"):
                continue
            if child["child_page"].get("title", "").endswith(f"[{run_id}]"):
                page = await self._get_page(child["id"])
                if not page.get("in_trash"):
                    if await self._has_end_marker(child["id"]):
                        return ExternalRef(id=child["id"], url=page.get("url", ""))
                    partial = True
        if partial:
            raise ToolError("Notion: 일부만 작성된 보고서 페이지가 있습니다. 직접 확인해 주세요.")
        return None

    async def execute(self, run_id: str, briefing: Briefing, refs: dict[str, ExternalRef]) -> ExternalRef:
        parent = require("NOTION_PARENT_PAGE_ID")
        title = f"금융 뉴스 브리핑 {briefing.date} [{run_id}]"
        first, *rest = split_batches(build_blocks(briefing))
        response = await self._call(
            "POST",
            "/pages",
            write=True,
            json={
                "parent": {"page_id": parent},
                "properties": {"title": {"title": [{"type": "text", "text": {"content": title}}]}},
                "children": first,
            },
        )
        page = read_json(response, "Notion", write=True)
        if not page.get("id"):
            raise OutcomeUnknown("Notion: 응답에 페이지 ID가 없어 결과를 알 수 없습니다.")
        ref = ExternalRef(id=page["id"], url=page.get("url", ""))
        try:
            for batch in rest:
                await self._call(
                    "PATCH", f"/blocks/{quote(ref.id, safe='')}/children", write=True,
                    json={"children": batch},
                )
        except (ToolError, OutcomeUnknown) as error:
            await self._discard_partial(ref, error)
        return ref

    async def _discard_partial(self, ref: ExternalRef, error: Exception) -> None:
        """이어 쓰기에 실패하면 반쪽 페이지를 휴지통으로 보낸다.

        성공하면 ToolError(남은 변경 없음), 실패하면 OutcomeUnknown.
        남은 반쪽 페이지는 find_existing이 돌려주지 않고 오류를 내므로 실행은 MANUAL_REQUIRED가 된다.
        """
        try:
            await self._trash(ref.id)
        except (ToolError, OutcomeUnknown):
            raise OutcomeUnknown("Notion: 보고서가 일부만 작성되었고 정리하지 못했습니다.") from None
        retryable = getattr(error, "retryable", True)
        raise ToolError(
            "Notion: 보고서를 끝까지 작성하지 못해 만든 페이지를 휴지통으로 옮겼습니다.",
            retryable=retryable,
        ) from None

    async def verify(self, ref: ExternalRef) -> bool:
        if (await self._get_page(ref.id)).get("in_trash"):
            return False
        return await self._has_end_marker(ref.id)

    async def _has_end_marker(self, page_id: str) -> bool:
        async for child in self._children(page_id):
            if child.get("type") == "paragraph":
                parts = child["paragraph"].get("rich_text", [])
                if "".join(p.get("plain_text", "") for p in parts) == END_MARKER:
                    return True
        return False

    async def compensate(self, ref: ExternalRef) -> None:
        if not (await self._get_page(ref.id)).get("in_trash"):
            await self._trash(ref.id)

    async def is_compensated(self, ref: ExternalRef) -> bool:
        return bool((await self._get_page(ref.id)).get("in_trash"))

    async def check_access(self) -> None:
        """읽기 전용 점검."""
        parent = require("NOTION_PARENT_PAGE_ID")
        await self._get_page(parent)
        await self._call("GET", f"/blocks/{quote(parent, safe='')}/children", write=False,
                         params={"page_size": 1})

    async def _trash(self, page_id: str) -> None:
        await self._call("PATCH", f"/pages/{quote(page_id, safe='')}", write=True,
                         json={"in_trash": True})

    async def _get_page(self, page_id: str) -> dict:
        response = await self._call("GET", f"/pages/{quote(page_id, safe='')}", write=False)
        return read_json(response, "Notion", write=False)

    async def _children(self, block_id: str):
        params = {"page_size": 100}
        for _ in range(MAX_LIST_PAGES):
            response = await self._call(
                "GET", f"/blocks/{quote(block_id, safe='')}/children", write=False, params=params
            )
            data = read_json(response, "Notion", write=False)
            if not isinstance(data.get("results"), list):  # "없음"으로 오해하지 않는다.
                raise ToolError("Notion: 하위 블록 응답을 해석할 수 없습니다.", retryable=True)
            for child in data["results"]:
                yield child
            if not data.get("has_more"):
                return
            params = {"page_size": 100, "start_cursor": data.get("next_cursor")}
        raise ToolError("Notion: 하위 블록이 너무 많아 끝까지 조회하지 못했습니다.")

    async def _call(self, method: str, path: str, *, write: bool, **kwargs) -> httpx.Response:
        headers = {
            "Authorization": f"Bearer {require_token('NOTION_TOKEN')}",
            "Notion-Version": VERSION,
        }
        return await send(
            self._transport, "Notion", method, API + path, write=write, headers=headers, **kwargs
        )
