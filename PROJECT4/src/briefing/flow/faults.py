"""시연용 실패 주입. 환경변수 FAULT(쉼표로 여러 개)가 있을 때만 동작한다. 기본은 꺼짐.

<도구>_fail               실행이 확정 실패(외부 변경 없음)
<도구>_retryable          실행이 재시도 가능 오류
<도구>_timeout            요청을 보내지 않고 결과 불명 처리 -> MANUAL_REQUIRED
<도구>_timeout_after_write 실제로 쓴 뒤 응답만 잃음 -> 조회로 확인하고 계속
<도구>_compensate_fail    보상 호출 실패
bad_llm                   LLM이 허용 값 밖의 출력만 냄(수집은 실제, 검증·재시도 제한 확인)
"""
import logging

from briefing.ports import OutcomeUnknown, ToolError

log = logging.getLogger("briefing.fault")
STEP_FAULTS = ("fail", "retryable", "timeout", "timeout_after_write", "compensate_fail")
KNOWN = {f"{tool}_{kind}" for tool in ("sheets", "notion", "slack") for kind in STEP_FAULTS} | {"bad_llm"}
TAG = "[FAULT 주입]"


def parse_faults(value: str) -> set[str]:
    faults = {name.strip() for name in value.split(",") if name.strip()}
    if faults - KNOWN:
        raise ValueError(f"알 수 없는 FAULT 값: {sorted(faults - KNOWN)}")
    if faults:
        log.warning("%s 실패 주입이 켜져 있습니다: %s", TAG, sorted(faults))
    return faults


class BrokenLLM:
    """허용 값 밖의 출력만 내는 가짜 LLM. 실제 수집기의 스키마 검증과 재시도 제한을 그대로 통과시킨다."""

    def with_structured_output(self, schema):
        return self

    async def ainvoke(self, messages):
        log.warning("%s bad_llm", TAG)
        return {"groups": [{"article_ids": ["none"], "decision": "UNKNOWN"}]}


class FaultyStep:
    """실제 어댑터를 감싸서 지정한 지점에서만 실패시킨다. 조회는 항상 실제 어댑터를 쓴다."""

    def __init__(self, step, faults: set[str]):
        self.step, self.faults, self.name = step, faults, step.name
        self.find_existing, self.verify, self.is_compensated = step.find_existing, step.verify, step.is_compensated

    def _on(self, kind: str) -> bool:
        if f"{self.name}_{kind}" not in self.faults:
            return False
        log.warning("%s %s_%s", TAG, self.name, kind)
        return True

    async def execute(self, run_id, briefing, refs):
        if self._on("fail"):
            raise ToolError(f"{TAG} {self.name} 실행 실패")
        if self._on("retryable"):
            raise ToolError(f"{TAG} {self.name} 일시 오류", retryable=True)
        if self._on("timeout"):
            raise OutcomeUnknown(f"{TAG} {self.name} timeout")
        ref = await self.step.execute(run_id, briefing, refs)
        if self._on("timeout_after_write"):
            raise OutcomeUnknown(f"{TAG} {self.name} 응답 유실")
        return ref

    async def compensate(self, ref):
        if self._on("compensate_fail"):
            raise ToolError(f"{TAG} {self.name} 보상 실패")
        await self.step.compensate(ref)
