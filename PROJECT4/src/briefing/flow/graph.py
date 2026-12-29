"""LangGraph 흐름.

collect -> validate -> plan -> gate -> approval(interrupt) -> sheets -> notion -> slack -> verify
                                                                 └ 실패 -> compensate

승인 전 노드에서는 외부 쓰기를 하지 않는다. 쓰기 안전 규칙은 _execute를 참고.
"""
import asyncio
import time
from typing import Any, TypedDict

from langgraph.graph import END, START, StateGraph
from langgraph.types import interrupt

from briefing.flow.audit import AuditLog, describe, mask_target
from briefing.flow.store import Store
from briefing.models import Briefing, Evidence, ExternalRef, RunStatus as S
from briefing.ports import ToolError

MAX_RETRIES = 2          # 첫 시도 외 추가 시도 횟수
CALL_TIMEOUT = 120       # 외부 호출 1건의 최대 시간(초). Notion은 여러 번 나눠 쓴다.

MANUAL_GUIDE = {
    "sheets": "Google Sheets 원장 탭에서 run_id({run_id}) 행을 찾아 C열(status)을 CANCELLED로 바꾸세요(행은 지우지 않습니다).",
    "notion": "Notion 상위 페이지 아래에서 run_id({run_id}) 보고서를 찾아 휴지통으로 옮기세요.",
    "slack": "Slack 테스트 채널에서 run_id({run_id}) 메시지를 삭제하고, 이미 읽혔다면 정정 안내를 보내세요.",
}


class State(TypedDict, total=False):
    """체크포인터에 저장되므로 문자열, 숫자, list, dict만 담는다."""
    run_id: str
    event_key: str
    date: str
    status: str
    briefing: dict | None
    plan: list[dict]
    risks: list[str]
    approval: dict | None
    completed: list[str]
    refs: dict[str, dict]
    errors: list[str]
    retries: dict[str, int]
    compensation: list[dict]
    manual: dict | None


class Flow:
    def __init__(self, collect, steps, store: Store, audit: AuditLog, *,
                 targets: dict[str, str] | None = None, retry_delay: float = 1.0):
        self.collect, self.steps = collect, list(steps)
        self.store, self.audit = store, audit
        self.targets, self.retry_delay = targets or {}, retry_delay

    # ---------- 공통 도우미 ----------
    def _log(self, state: State, node: str, **fields) -> None:
        self.audit.write(node, run_id=state["run_id"], event_key=state["event_key"], **fields)

    def _move(self, state: State, node: str, status: S, **update) -> dict:
        self._log(state, node, transition=f"{state['status']}->{status}",
                  error=update["errors"][-1] if status in (S.FAILED, S.COMPENSATING, S.MANUAL_REQUIRED)
                  and update.get("errors") else None)
        self.store.set_status(state["run_id"], status.value)
        return {**update, "status": status.value}

    async def _call(self, state: State, node: str, tool: str, operation: str, func, *args,
                    retries: int = 0, ref: ExternalRef | None = None):
        """외부 호출 1건을 실행하고 감사로그를 남긴다. 예외는 그대로 올린다."""
        started = time.perf_counter()
        fields = {"tool": tool, "operation": operation, "retries": retries,
                  "target": mask_target(self.targets.get(tool)), "external_id": ref.id if ref else None}
        try:
            result = await asyncio.wait_for(func(*args), CALL_TIMEOUT)
        except Exception as error:
            self._log(state, node, **fields, result="error", error=describe(error),
                      duration_ms=round((time.perf_counter() - started) * 1000))
            raise
        if isinstance(result, ExternalRef):
            fields["external_id"] = result.id
        outcome = "ok" if operation in ("execute", "compensate") else str(
            result.id if isinstance(result, ExternalRef) else result)
        self._log(state, node, **fields, result=outcome,
                  duration_ms=round((time.perf_counter() - started) * 1000))
        return result

    async def _read(self, state: State, node: str, tool: str, operation: str, func, *args, ref=None):
        """읽기는 변경이 없으므로 제한 횟수까지 다시 시도한다(non-retryable ToolError는 즉시 중단)."""
        for attempt in range(MAX_RETRIES + 1):
            try:
                return await self._call(state, node, tool, operation, func, *args, retries=attempt, ref=ref)
            except Exception as error:
                final = isinstance(error, ToolError) and not error.retryable
                if final or attempt == MAX_RETRIES:
                    raise
                await asyncio.sleep(self.retry_delay)

    def _manual(self, state: State, node: str, reason: str, leftovers: list[dict], **update) -> dict:
        """사람이 처리해야 하는 상태. 남은 객체와 복구 절차를 남긴다."""
        run_id = state["run_id"]
        manual = {
            "reason": reason,
            "owner": (state.get("approval") or {}).get("approver_id", "승인자"),
            "leftovers": leftovers,
            "instructions": [MANUAL_GUIDE.get(item["tool"], "{run_id} 객체를 직접 확인하세요.").format(run_id=run_id)
                             for item in leftovers],
        }
        self._log(state, node, operation="manual_required", result=reason,
                  leftovers=[f"{item['tool']}:{item['id'] or '확인필요'}" for item in leftovers])
        errors = [*state.get("errors", []), *update.pop("new_errors", []), reason]
        return self._move(state, node, S.MANUAL_REQUIRED, manual=manual, errors=errors, **update)

    @staticmethod
    def _leftover(tool: str, refs: dict, note: str) -> dict:
        ref = refs.get(tool, {})
        return {"tool": tool, "id": ref.get("id", ""), "url": ref.get("url", ""), "note": note}

    def _end_safely(self, state: State, node: str, reason: str) -> dict:
        """외부 쓰기 전의 실패."""
        return self._move(state, node, S.FAILED, errors=[*state.get("errors", []), reason])

    # ---------- 승인 전 노드 (읽기/준비만) ----------
    async def collect_node(self, state: State) -> dict:
        started = time.perf_counter()
        try:
            briefing = await self.collect(state["date"])
            data = briefing.model_dump(mode="json")
        except Exception as error:  # LLM 출력 검증 실패 포함
            return self._end_safely(state, "collect", f"수집/LLM 실패: {describe(error)}")
        self._log(state, "collect", operation="build_briefing", result=f"items={len(data['items'])}",
                  collected=data["collected"], dropped=data["dropped"], source_errors=data["source_errors"],
                  duration_ms=round((time.perf_counter() - started) * 1000))
        return {"briefing": data}

    async def validate_node(self, state: State) -> dict:
        try:
            briefing = Briefing.model_validate(state["briefing"])
        except ValueError as error:
            return self._end_safely(state, "validate", f"브리핑 형식 오류: {describe(error)}")
        if not briefing.items:
            return self._end_safely(state, "validate", "게시할 기사가 0건이라 종료합니다."
                                    f" (수집 실패 출처 {len(briefing.source_errors)}곳)")
        if briefing.date != state["date"]:
            return self._end_safely(state, "validate", "브리핑 날짜가 실행 날짜와 다릅니다.")
        urls = [url for item in briefing.items for url in item.sources]
        if any(not item.sources for item in briefing.items) or not all(
                url.lower().startswith(("http://", "https://")) for url in urls):
            return self._end_safely(state, "validate", "출처 URL이 없거나 http(s)가 아닙니다.")
        return self._move(state, "validate", S.VALIDATED)

    async def plan_node(self, state: State) -> dict:
        briefing = Briefing.model_validate(state["briefing"])
        actions = {"sheets": f"원장에 브리핑 {len(briefing.items)}건 기록",
                   "notion": "보고서 페이지 1개 생성",
                   "slack": "채널에 요약 메시지 1건 게시"}
        plan = [{"order": i, "tool": step.name, "target": self.targets.get(step.name, step.name),
                 "action": actions.get(step.name, "객체 생성")} for i, step in enumerate(self.steps, 1)]
        single = sum(item.evidence == Evidence.SINGLE for item in briefing.items)
        risks = ["Slack 게시는 삭제해도 이미 읽은 사람에게는 되돌릴 수 없어 마지막에 실행합니다.",
                 "요약은 LLM이 작성했으므로 원문 링크를 확인하세요. 매매 추천이 아닙니다."]
        if single:
            risks.append(f"매체 1곳만 확인된 항목이 {single}건 있습니다.")
        if briefing.source_errors:
            risks.append(f"수집에 실패한 출처가 {len(briefing.source_errors)}곳 있습니다.")
        return self._move(state, "plan", S.PLANNED, plan=plan, risks=risks)

    async def gate_node(self, state: State) -> dict:
        return self._move(state, "gate", S.WAITING_APPROVAL)

    async def approval_node(self, state: State) -> dict:
        # interrupt 앞에는 부수효과를 두지 않는다(재개할 때 이 노드는 처음부터 다시 실행된다).
        decision = interrupt({"run_id": state["run_id"], "plan": state["plan"]})
        action = decision.get("action")
        self._log(state, "approval", decision=action, approver=decision.get("approver_id"))
        status = S.EXECUTING if action == "APPROVE" else S.REJECTED
        return self._move(state, "approval", status, approval=decision)

    # ---------- 승인 후 노드 ----------
    async def _execute(self, state: State, step) -> dict:
        """쓰기 안전 규칙

        1. 항상 find_existing을 먼저 한다(노드가 다시 실행돼도 중복 생성 없음).
        2. 쓰기 직전에 intent를 저장한다. intent가 있는데 조회에 없으면 '늦게 반영될 수 있음'이므로 재전송하지 않는다.
        3. 결과 불명(OutcomeUnknown 등)은 조회로 확인만 한다. 못 찾으면 MANUAL_REQUIRED.
        4. 조회로 찾아도 verify가 True일 때만 완료. False면 반쪽 객체이므로 보상(취소 확인) 후 다시 쓴다.
        5. 다시 쓰기는 '변경 없음이 확실한' retryable ToolError와 4번에만, 합쳐서 최대 MAX_RETRIES번.
        """
        name, run_id = step.name, state["run_id"]
        briefing = Briefing.model_validate(state["briefing"])
        refs = {key: ExternalRef(**value) for key, value in state.get("refs", {}).items()}
        attempt = 0
        unknown = ""  # 직전 execute의 결과 불명 사유
        while True:
            try:
                found = await self._read(state, name, name, "find_existing", step.find_existing, run_id)
            except Exception as error:
                if self.store.has_intent(run_id, name):
                    return self._unknown(state, name, f"{name}: 이전 쓰기 여부를 조회할 수 없습니다. {describe(error)}", attempt)
                return self._fail(state, name, f"{name} 사전 조회 실패: {describe(error)}", attempt)
            if not found and self.store.has_intent(run_id, name):
                return self._unknown(state, name, unknown or f"{name}: 이전에 보낸 쓰기의 결과를 알 수 없습니다.", attempt)

            if not found:
                if not self.store.set_intent(run_id, name):  # 다른 프로세스가 먼저 쓰는 중
                    return self._unknown(state, name, f"{name}: 다른 실행 흐름이 같은 쓰기를 보냈습니다.", attempt)
                try:
                    ref = await self._call(state, name, name, "execute", step.execute,
                                           run_id, briefing, refs, retries=attempt)
                    return self._done(state, name, ref, attempt)
                except ToolError as error:  # 외부 변경이 없음이 확실
                    self.store.clear_intent(run_id, name)
                    if error.retryable and attempt < MAX_RETRIES:
                        attempt += 1
                        await asyncio.sleep(self.retry_delay * attempt)
                        continue
                    return self._fail(state, name, f"{name} 실행 실패: {describe(error)}", attempt)
                except Exception as error:  # OutcomeUnknown, timeout, 예상 못 한 오류
                    unknown = f"{name} 쓰기 결과 불명: {describe(error)}"
                    found = await self._search_after_unknown(state, step)
                    if not found:
                        return self._unknown(state, name, unknown, attempt)

            # 조회로 찾은 객체는 온전한지 확인해야 완료다
            try:
                complete = await self._read(state, name, name, "verify", step.verify, found, ref=found)
            except Exception as error:
                return self._unknown(state, name, f"{name}: 찾은 객체를 확인할 수 없습니다. {describe(error)}",
                                     attempt, found)
            if complete:
                return self._done(state, name, found, attempt)
            error_text = await self._compensate_one(state, step, found)
            self._log(state, name, tool=name, external_id=found.id, operation="cleanup_partial",
                      compensation="failed" if error_text else "ok", error=error_text or None)
            if error_text:
                return self._unknown(state, name, f"{name} 일부만 작성된 객체 정리 실패: {error_text}", attempt, found)
            self.store.clear_intent(run_id, name)  # 도착한 것을 확인하고 취소했으므로 다시 써도 안전
            if attempt >= MAX_RETRIES:
                return self._fail(state, name, f"{name} 온전한 객체를 만들지 못했습니다.", attempt)
            attempt += 1

    async def _search_after_unknown(self, state: State, step) -> ExternalRef | None:
        for check in range(MAX_RETRIES + 1):
            await asyncio.sleep(self.retry_delay * check)
            try:
                found = await self._call(state, step.name, step.name, "find_existing",
                                         step.find_existing, state["run_id"], retries=check)
            except Exception:
                continue
            if found:
                return found
        return None

    @staticmethod
    def _retries(state: State, name: str, count: int) -> dict:
        return {**state.get("retries", {}), name: count}

    def _done(self, state: State, name: str, ref: ExternalRef, attempt: int) -> dict:
        return {"completed": [*state.get("completed", []), name],
                "refs": {**state.get("refs", {}), name: ref.model_dump()},
                "retries": self._retries(state, name, attempt)}

    def _fail(self, state: State, name: str, reason: str, attempt: int) -> dict:
        errors = [*state.get("errors", []), reason]
        status = S.COMPENSATING if state.get("completed") else S.FAILED
        return self._move(state, name, status, errors=errors, retries=self._retries(state, name, attempt))

    def _unknown(self, state: State, name: str, reason: str, attempt: int,
                 found: ExternalRef | None = None) -> dict:
        # 불명 상태에서는 앞 단계를 자동으로 되돌리지 않는다. 사람이 확인한 뒤 결정한다.
        refs = {**state.get("refs", {}), **({name: found.model_dump()} if found else {})}
        leftovers = [self._leftover(done, refs, "생성 완료") for done in state.get("completed", [])]
        leftovers.append(self._leftover(name, refs, "결과 불명: 지금 없어도 나중에 생길 수 있음"))
        return self._manual(state, name, reason, leftovers, retries=self._retries(state, name, attempt))

    async def verify_node(self, state: State) -> dict:
        refs = state["refs"]
        for step in self.steps:
            ref = ExternalRef(**refs[step.name])
            try:
                ok = await self._read(state, "verify", step.name, "verify", step.verify, ref, ref=ref)
            except Exception as error:  # 조회 불가: 정상 객체를 지우지 않고 사람에게 넘긴다
                leftovers = [self._leftover(name, refs, "확인 필요") for name in state["completed"]]
                return self._manual(state, "verify", f"{step.name} 결과 확인 불가: {describe(error)}", leftovers)
            if not ok:
                reason = f"{step.name} 결과 확인 실패"
                return self._move(state, "verify", S.COMPENSATING, errors=[*state.get("errors", []), reason])
        return self._move(state, "verify", S.SUCCEEDED)

    async def compensate_node(self, state: State) -> dict:
        by_name = {step.name: step for step in self.steps}
        results, errors, leftovers = [], [], []
        for name in reversed(state["completed"]):
            step, ref = by_name[name], ExternalRef(**state["refs"][name])
            error_text = await self._compensate_one(state, step, ref)
            results.append({"tool": name, "id": ref.id, "ok": not error_text, "error": error_text})
            self._log(state, "compensate", tool=name, external_id=ref.id,
                      compensation="ok" if not error_text else "failed", error=error_text or None)
            if error_text:
                errors.append(f"{name} 보상 실패: {error_text}")
                leftovers.append(self._leftover(name, state["refs"], "보상되지 않고 남아 있음"))
        if leftovers:
            return self._manual(state, "compensate", "보상 실패", leftovers,
                                compensation=results, new_errors=errors)
        return self._move(state, "compensate", S.COMPENSATED, compensation=results)

    async def _compensate_one(self, state: State, step, ref: ExternalRef) -> str:
        """보상 후 다시 조회한다. 성공이면 '', 실패면 오류 설명. compensate는 여러 번 호출해도 안전하다."""
        error_text = ""
        for attempt in range(MAX_RETRIES + 1):
            retry = False
            try:
                await self._call(state, "compensate", step.name, "compensate", step.compensate,
                                 ref, retries=attempt, ref=ref)
            except Exception as error:
                error_text = describe(error)
                retry = isinstance(error, ToolError) and error.retryable
            try:  # 호출이 오류여도 실제로는 취소됐을 수 있으니 항상 조회한다
                if await self._read(state, "compensate", step.name, "is_compensated",
                                    step.is_compensated, ref, ref=ref):
                    return ""
                error_text = error_text or "보상 후 조회에서 객체가 남아 있음"
            except Exception as error:
                return f"보상 확인 조회 실패: {describe(error)}"
            if not retry or attempt == MAX_RETRIES:
                break
            await asyncio.sleep(self.retry_delay)
        return error_text

    # ---------- 그래프 조립 ----------
    def build(self, checkpointer):
        graph = StateGraph(State)
        for name, node in [("collect", self.collect_node), ("validate", self.validate_node),
                           ("plan", self.plan_node), ("gate", self.gate_node),
                           ("approval", self.approval_node), ("verify", self.verify_node),
                           ("compensate", self.compensate_node)]:
            graph.add_node(name, node)

        names = [step.name for step in self.steps]
        for step in self.steps:
            async def run_step(state: State, step=step) -> dict:
                return await self._execute(state, step)
            graph.add_node(step.name, run_step)

        def go(next_node: str, expected: S):
            """상태가 expected면 다음 노드, 보상 상태면 compensate, 그 외는 종료."""
            def route(state: State) -> str:
                if state["status"] == expected:
                    return next_node
                return "compensate" if state["status"] == S.COMPENSATING else END
            targets = [next_node, END] + (["compensate"] if expected == S.EXECUTING else [])
            return route, targets

        graph.add_edge(START, "collect")
        graph.add_conditional_edges("collect", *go("validate", S.RECEIVED))
        graph.add_conditional_edges("validate", *go("plan", S.VALIDATED))
        graph.add_edge("plan", "gate")
        graph.add_edge("gate", "approval")
        graph.add_conditional_edges("approval", *go(names[0], S.EXECUTING))
        for current, following in zip(names, [*names[1:], "verify"]):
            graph.add_conditional_edges(current, *go(following, S.EXECUTING))
        graph.add_conditional_edges(
            "verify", lambda s: "compensate" if s["status"] == S.COMPENSATING else END, ["compensate", END])
        graph.add_edge("compensate", END)
        return graph.compile(checkpointer=checkpointer)
