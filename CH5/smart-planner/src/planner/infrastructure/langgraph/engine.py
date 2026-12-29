from typing import Any

from langchain_core.messages import BaseMessage, HumanMessage, ToolMessage
from langgraph.types import Command

from planner.domain.enums import ApprovalAction, PlanStatus
from planner.domain.plan import ApprovalDecision
from planner.domain.service.workflow_service import PlannerWorkflowEngine, WorkflowExecutionResult
from planner.infrastructure.langgraph.workflow import build_workflow_graph
from shared.core.exceptions import BadRequestException
from shared.core.logger import get_logger
from shared.infra.database import DatabaseManager
from shared.infra.observability import ObservabilityManager

logger = get_logger(__file__)


def _extract_text_content(content: Any) -> str:
    """AIMessage content가 list[dict] 형태일 경우 text만 안전하게 병합 추출"""
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        texts = []
        for item in content:
            if isinstance(item, str):
                texts.append(item)
            elif isinstance(item, dict) and "text" in item:
                texts.append(str(item["text"]))
        return "\n".join(texts)
    return str(content)


def _interrupt_value(snapshot) -> dict | None:
    for task in snapshot.tasks:
        if task.interrupts:
            return task.interrupts[0].value
    return None


def _has_unanswered_tool_calls(messages: list[BaseMessage]) -> bool:
    answered = {m.tool_call_id for m in messages if isinstance(m, ToolMessage)}
    return any(
        call["id"] not in answered
        for m in messages
        for call in getattr(m, "tool_calls", None) or []
    )


class LangGraphPlannerEngine(PlannerWorkflowEngine):
    def __init__(self, db_manager: DatabaseManager):
        self._db_manager = db_manager
        self._base_graph = build_workflow_graph()

    async def run_initial_plan(
        self,
        thread_id: str,
        city: str,
        max_budget: float,
        prompt: str,
    ) -> WorkflowExecutionResult:
        handler = ObservabilityManager.get_langfuse_handler()

        async with self._db_manager.pool.connection() as conn:
            checkpointer = self._db_manager.get_checkpointer(conn)
            app = self._base_graph.compile(checkpointer=checkpointer)

            config = {
                "configurable": {"thread_id": thread_id},
                "callbacks": [handler],
                "metadata": {
                    "langfuse_session_id": thread_id,
                    "langfuse_tags": ["initial_plan", city, "gpt-6-luna"],
                },
            }
            initial_state = {
                "messages": [HumanMessage(content=f"목적지: {city}, 가용 예산: {max_budget:,.0f}원. 요구사항: {prompt}")],
                "city": city,
                "max_budget": max_budget,
                "weather_risk": False,
                "plan_b_triggered": False,
                "requires_human_review": False,
                "human_approved": False,
                "review_comments": [],
                "iteration_count": 0,
            }

            output = await app.ainvoke(initial_state, config=config)
            state_snapshot = await app.aget_state(config)
            is_interrupted = bool(state_snapshot.next)

            # 텍스트 추출 헬퍼 함수 적용
            plan_text = _extract_text_content(output["messages"][-1].content)

            return WorkflowExecutionResult(
                thread_id=thread_id,
                status=PlanStatus.WAITING_APPROVAL if is_interrupted else PlanStatus.CONFIRMED,
                plan_content=plan_text,
                is_interrupted=is_interrupted,
                interrupt_payload=_interrupt_value(state_snapshot) if is_interrupted else None,
            )

    async def resume_with_decision(
        self,
        thread_id: str,
        decision: ApprovalDecision,
    ) -> WorkflowExecutionResult:
        if decision.action == ApprovalAction.MODIFY and not (decision.comment or "").strip():
            raise BadRequestException("MODIFY 요청에는 comment(수정 지시사항)가 필요합니다.")

        handler = ObservabilityManager.get_langfuse_handler()

        async with self._db_manager.pool.connection() as conn:
            checkpointer = self._db_manager.get_checkpointer(conn)
            app = self._base_graph.compile(checkpointer=checkpointer)

            config = {
                "configurable": {"thread_id": thread_id},
                "callbacks": [handler],
                "metadata": {
                    "langfuse_session_id": thread_id,
                    "langfuse_tags": ["hitl_resume"],
                },
            }
            state_snapshot = await app.aget_state(config)
            if not state_snapshot.next:
                raise BadRequestException("현재 승인 대기 중인 세션이 아닙니다.")

            resume_cmd = Command(resume={
                "action": decision.action.value,
                "comment": decision.comment,
                "override_budget": decision.override_budget,
            })
            output = await app.ainvoke(resume_cmd, config=config)
            after_snapshot = await app.aget_state(config)
            is_interrupted = bool(after_snapshot.next)

            if is_interrupted:
                status = PlanStatus.WAITING_APPROVAL
            elif after_snapshot.values.get("human_approved"):
                status = PlanStatus.CONFIRMED
            else:
                status = PlanStatus.DRAFT

            # 텍스트 추출 헬퍼 함수 적용
            plan_text = _extract_text_content(output["messages"][-1].content)

            return WorkflowExecutionResult(
                thread_id=thread_id,
                status=status,
                plan_content=plan_text,
                is_interrupted=is_interrupted,
                interrupt_payload=_interrupt_value(after_snapshot) if is_interrupted else None,
            )

    async def rollback_to_checkpoint(
        self,
        thread_id: str,
        steps_back: int,
        override_instruction: str,
    ) -> WorkflowExecutionResult:
        handler = ObservabilityManager.get_langfuse_handler()

        async with self._db_manager.pool.connection() as conn:
            checkpointer = self._db_manager.get_checkpointer(conn)
            app = self._base_graph.compile(checkpointer=checkpointer)

            config = {"configurable": {"thread_id": thread_id}}
            history = [s async for s in app.aget_state_history(config)]

            if len(history) <= steps_back:
                raise BadRequestException(f"되돌릴 체크포인트가 부족합니다. (저장된 스냅샷: {len(history)}개)")

            target_checkpoint = history[steps_back]
            target_messages = target_checkpoint.values.get("messages")
            if not target_messages or "city" not in target_checkpoint.values:
                raise BadRequestException("초기 상태의 체크포인트로는 되돌릴 수 없습니다. steps_back을 줄여 주세요.")
            if _has_unanswered_tool_calls(target_messages):
                raise BadRequestException("도구 실행 결과가 없는 시점으로는 되돌릴 수 없습니다. 다른 steps_back을 사용하세요.")

            target_checkpoint_id = target_checkpoint.config["configurable"]["checkpoint_id"]
            logger.info("[TimeTravel] 복원 목표 Checkpoint ID: %s", target_checkpoint_id)

            fork_config = {
                "configurable": {
                    "thread_id": thread_id,
                    "checkpoint_id": target_checkpoint_id,
                },
                "callbacks": [handler],
                "metadata": {
                    "langfuse_session_id": thread_id,
                    "langfuse_tags": ["time_travel_rollback"],
                },
            }
            output = await app.ainvoke(
                {"messages": [HumanMessage(content=override_instruction)], "requires_human_review": False},
                config=fork_config,
            )
            after_snapshot = await app.aget_state(config)
            is_interrupted = bool(after_snapshot.next)

            # 텍스트 추출 헬퍼 함수 적용
            plan_text = _extract_text_content(output["messages"][-1].content)

            return WorkflowExecutionResult(
                thread_id=thread_id,
                status=PlanStatus.WAITING_APPROVAL if is_interrupted else PlanStatus.ROLLED_BACK,
                plan_content=plan_text,
                is_interrupted=is_interrupted,
                interrupt_payload={"restored_checkpoint_id": target_checkpoint_id},
            )
