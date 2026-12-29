"""외부 도구 어댑터와 수집기의 계약."""
from typing import Protocol

from briefing.models import Briefing, ExternalRef


class ToolError(Exception):
    """호출이 실패했고 외부에 변경이 없었음이 확실하다. retryable이면 다시 시도할 수 있다."""

    def __init__(self, message: str, *, retryable: bool = False):
        super().__init__(message)
        self.retryable = retryable


class OutcomeUnknown(Exception):
    """쓰기 요청의 결과를 모른다(timeout, 연결 끊김, 5xx). 조회 없이 다시 보내면 안 된다."""


class ExternalStep(Protocol):
    name: str  # "sheets" | "notion" | "slack"

    async def find_existing(self, run_id: str) -> ExternalRef | None:
        """run_id로 이미 만든 객체를 조회한다. 없으면 None. 조회 실패는 ToolError."""

    async def execute(self, run_id: str, briefing: Briefing, refs: dict[str, ExternalRef]) -> ExternalRef:
        """쓰기 1회. refs는 앞 단계 결과. 실패는 ToolError, 결과 불명은 OutcomeUnknown."""

    async def verify(self, ref: ExternalRef) -> bool:
        """외부에서 다시 조회해 정상 상태로 존재하는지 확인한다."""

    async def compensate(self, ref: ExternalRef) -> None:
        """생성 객체를 취소/보관/삭제한다. 이미 취소됐으면 성공으로 본다."""

    async def is_compensated(self, ref: ExternalRef) -> bool:
        """외부에서 다시 조회해 취소 상태인지 확인한다."""
