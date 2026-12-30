"""Slack 게시. 본문 마지막 줄의 run_id 표식으로 다시 찾는다. 보상은 메시지 삭제.

메시지 metadata는 쓰지 않는다. 공식 오류 설명(metadata_must_be_sent_from_app)은 app-level
token이 필요하다고 되어 있어 bot token으로 확실히 동작한다고 볼 수 없다.

Slack은 실패해도 HTTP 200에 ok:false를 준다.
"""
import httpx

from briefing.models import Briefing, Category, ExternalRef
from briefing.ports import OutcomeUnknown, ToolError
from briefing.tools.base import read_json, require, require_token, safe_code, send

API = "https://slack.com/api"
HISTORY_PAGES = 50  # 한 번에 200개씩, 최근 10000개 메시지까지 찾는다
RATE_LIMITED = {"ratelimited", "rate_limited"}
# 요청이 거절되어 아무것도 바뀌지 않았음이 확실한 오류. 그 밖의 쓰기 오류는 결과 불명.
REJECTED = RATE_LIMITED | {
    "access_denied", "accesslimited", "account_inactive", "app_access_restricted", "invalid_auth",
    "missing_scope", "not_allowed_token_type", "not_authed", "team_access_not_granted",
    "token_expired", "token_revoked", "org_login_required", "enterprise_is_restricted",
    "channel_not_found", "invalid_channel_id", "is_archived", "not_in_channel", "no_permission",
    "posting_to_channel_denied", "restricted_action", "restricted_action_read_only_channel",
    "restricted_action_thread_only_channel", "restricted_action_non_threadable_channel",
    "message_limit_exceeded", "invalid_arguments", "invalid_arg_name", "invalid_array_arg",
    "missing_argument", "no_text", "invalid_form_data", "invalid_post_type", "missing_post_type",
    "invalid_charset", "invalid_metadata_format", "invalid_metadata_schema",
    "metadata_must_be_sent_from_app", "metadata_too_large", "cant_delete_message",
    "message_not_found",
}


def escape(text: str) -> str:
    """Slack 제어 문자(<!channel> 같은 것)를 막는다."""
    return text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def marker(run_id: str) -> str:
    return f"run: {run_id}"


def build_text(briefing: Briefing, notion_url: str) -> str:
    counts = {c: sum(item.category == c for item in briefing.items) for c in Category}
    lines = [
        f"*금융 뉴스 브리핑 {escape(briefing.date)}*",
        f"거시경제 {counts[Category.MACRO]}건, 상장기업 {counts[Category.LISTED]}건, "
        f"비상장기업 {counts[Category.UNLISTED]}건, 금융권 단건 {counts[Category.DEAL]}건, "
        f"부동산 {counts[Category.REALESTATE]}건",
    ]
    if briefing.insight:
        lines.append(f"오늘의 테제: {escape(briefing.insight.thesis.text[:400])}")
    lines += [f"- {escape(item.headline[:150])}" for item in briefing.items[:5]]
    lines.append(f"<{escape(notion_url)}|Notion 보고서 열기>")
    lines.append("교육용 자료이며 투자 권유가 아닙니다.")
    return "\n".join(lines)


class SlackStep:
    name = "slack"

    def __init__(self, transport: httpx.AsyncBaseTransport | None = None):
        self._transport = transport

    async def find_existing(self, run_id: str) -> ExternalRef | None:
        params = {"limit": 200}
        for _ in range(HISTORY_PAGES):
            data = await self._history(params)
            for message in data["messages"]:
                # 사람이 복사해 붙인 글은 bot_id가 없으므로 제외한다.
                if (
                    message.get("bot_id")
                    and message.get("subtype") != "tombstone"
                    and message.get("text", "").rstrip().split("\n")[-1] == marker(run_id)
                ):
                    return ExternalRef(id=message["ts"])
            cursor = (data.get("response_metadata") or {}).get("next_cursor")
            if not cursor:
                if data.get("has_more"):
                    break
                return None
            params = {"limit": 200, "cursor": cursor}
        raise ToolError("Slack: 채널 기록을 끝까지 조회하지 못해 게시 여부를 알 수 없습니다.")

    async def execute(self, run_id: str, briefing: Briefing, refs: dict[str, ExternalRef]) -> ExternalRef:
        notion = refs.get("notion")
        if not notion or not notion.url:
            raise ToolError("Slack: 게시할 Notion 보고서 주소가 없습니다.")
        data = await self._call(
            "POST",
            "chat.postMessage",
            write=True,
            json={
                "channel": require("SLACK_CHANNEL_ID"),
                "text": f"{build_text(briefing, notion.url)}\n{marker(run_id)}",
                "unfurl_links": False,
                "unfurl_media": False,
            },
        )
        if not data.get("ts"):
            raise OutcomeUnknown("Slack: 응답에 메시지 ID가 없어 결과를 알 수 없습니다.")
        return ExternalRef(id=data["ts"])

    async def verify(self, ref: ExternalRef) -> bool:
        data = await self._history(
            {"latest": ref.id, "oldest": ref.id, "inclusive": "true", "limit": 1}
        )
        return any(
            m.get("ts") == ref.id and m.get("subtype") != "tombstone"
            for m in data["messages"]
        )

    async def compensate(self, ref: ExternalRef) -> None:
        await self._call(
            "POST",
            "chat.delete",
            write=True,
            already_done="message_not_found",
            json={"channel": require("SLACK_CHANNEL_ID"), "ts": ref.id},
        )

    async def is_compensated(self, ref: ExternalRef) -> bool:
        return not await self.verify(ref)

    async def check_access(self) -> None:
        """읽기 전용 점검: 토큰과 채널 읽기 권한."""
        await self._call("GET", "auth.test", write=False)
        await self._history({"limit": 1})

    async def _history(self, params: dict) -> dict:
        query = {"channel": require("SLACK_CHANNEL_ID"), **params}
        data = await self._call("GET", "conversations.history", write=False, params=query)
        if not isinstance(data.get("messages"), list):  # "없음"으로 오해하지 않는다.
            raise ToolError("Slack: 채널 기록 응답을 해석할 수 없습니다.", retryable=True)
        return data

    async def _call(
        self, method: str, api_method: str, *, write: bool, already_done: str = "", **kwargs
    ) -> dict:
        headers = {"Authorization": f"Bearer {require_token('SLACK_BOT_TOKEN')}"}
        response = await send(
            self._transport, "Slack", method, f"{API}/{api_method}",
            write=write, headers=headers, **kwargs,
        )
        data = read_json(response, "Slack", write=write)
        if data.get("ok") is True:
            return data
        code = safe_code(data.get("error"))
        if already_done and code == already_done:
            return data
        if write and code not in REJECTED:
            raise OutcomeUnknown(f"Slack: 쓰기 결과를 알 수 없습니다 ({code}).")
        raise ToolError(f"Slack: 요청 실패 ({code}).", retryable=code in RATE_LIMITED)
