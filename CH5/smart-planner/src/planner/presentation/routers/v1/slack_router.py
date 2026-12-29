import json

from fastapi import APIRouter, Depends, Form, status

from planner.application.service import PlannerApplicationService
from planner.domain.enums import ApprovalAction
from planner.domain.plan import ApprovalDecision
from planner.presentation.dependencies import provide_planner_service
from shared.core.exceptions import BadRequestException
from shared.core.logger import get_logger

logger = get_logger(__file__)
router = APIRouter(prefix="/v1/slack", tags=["Slack Webhook"])


@router.post("/interactions", status_code=status.HTTP_200_OK)
async def handle_slack_interaction(
    payload: str = Form(),
    service: PlannerApplicationService = Depends(provide_planner_service),
) -> dict:
    try:
        data = json.loads(payload)
        actions = data.get("actions", [])
        if not actions:
            return {"status": "ignored"}

        action_value = json.loads(actions[0].get("value", "{}"))
        thread_id = action_value.get("thread_id")
        action = ApprovalAction(action_value.get("action", "APPROVE"))
        user_name = data.get("user", {}).get("name", "관리자")
    except (ValueError, TypeError, AttributeError, KeyError) as exc:
        raise BadRequestException("잘못된 Slack payload 형식입니다.") from exc
    if not isinstance(thread_id, str) or not thread_id:
        raise BadRequestException("Slack payload에 thread_id가 없습니다.")

    logger.info("[Slack] %s님이 %s 액션 클릭 (thread: %s)", user_name, action.value, thread_id)
    decision = ApprovalDecision(action=action, comment=f"Slack @{user_name}에 의해 {action.value} 처리됨")
    res = await service.resume_hitl_approval(thread_id, decision)

    status_text = "✅ 승인 완료" if action == ApprovalAction.APPROVE else "❌ 반려 완료"
    return {"replace_original": True, "text": f"{status_text} (처리자: @{user_name})\n\n*최종 일정 상태:* {res.status.value}"}
