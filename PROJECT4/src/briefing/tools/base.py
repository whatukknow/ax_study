"""세 어댑터가 함께 쓰는 설정 확인, HTTP 호출, 오류 변환.

오류 규칙
- ToolError: 외부에 변경이 없음이 확실한 실패
- OutcomeUnknown: 쓰기 요청의 결과를 모름 (어댑터 안에서 다시 보내지 않는다)
오류 메시지에는 토큰, 키, 응답 본문을 넣지 않는다.
"""
import asyncio
import re

import httpx

from briefing.config import env
from briefing.ports import OutcomeUnknown, ToolError

TIMEOUT = httpx.Timeout(20.0, connect=5.0)
READ_ATTEMPTS = 3


def require(name: str) -> str:
    """필수 환경 변수를 읽는다."""
    value = env(name)
    if not value:
        raise ToolError(f"환경 변수 {name} 이(가) 비어 있습니다. .env 파일에 값을 넣어 주세요.")
    return value


def require_token(name: str) -> str:
    """HTTP 헤더에 넣을 토큰. 한글이나 공백이 섞였으면 값 노출 없이 알려 준다."""
    value = require(name)
    if not re.fullmatch(r"[!-~]+", value):
        raise ToolError(f"환경 변수 {name} 에 한글이나 공백이 섞여 있습니다. 다시 복사해 주세요.")
    return value


def safe_code(value: object) -> str:
    """서버가 준 오류 코드 중 짧은 식별자만 메시지에 쓴다."""
    if isinstance(value, str) and re.fullmatch(r"[A-Za-z0-9_]{1,60}", value):
        return value
    return "unknown"


async def send(
    transport: httpx.AsyncBaseTransport | None,
    service: str,
    method: str,
    url: str,
    *,
    write: bool,
    **kwargs,
) -> httpx.Response:
    """요청을 보내고 2xx 응답만 돌려준다. 읽기만 정해진 횟수까지 다시 시도한다."""
    attempts = 1 if write else READ_ATTEMPTS
    async with httpx.AsyncClient(transport=transport, timeout=TIMEOUT) as client:
        for attempt in range(1, attempts + 1):
            wait = 0.5 * attempt
            try:
                response = await client.request(method, url, **kwargs)
            except (httpx.ConnectError, httpx.ConnectTimeout, httpx.PoolTimeout):
                error = ToolError(f"{service}: 서버에 연결하지 못했습니다.", retryable=True)
            except httpx.LocalProtocolError:
                raise ToolError(f"{service}: 요청을 만들 수 없습니다. 설정값을 확인해 주세요.") from None
            except httpx.RequestError as exc:
                if write:
                    raise OutcomeUnknown(
                        f"{service}: 쓰기 결과를 알 수 없습니다 ({type(exc).__name__})."
                    ) from None
                error = ToolError(f"{service}: 조회 중 통신 오류 ({type(exc).__name__}).", retryable=True)
            else:
                status = response.status_code
                if 200 <= status < 300:
                    return response
                if status >= 500 or status == 408:
                    if write:
                        raise OutcomeUnknown(f"{service}: 서버 오류 {status}, 쓰기 결과를 알 수 없습니다.")
                    error = ToolError(f"{service}: 서버 오류 {status}.", retryable=True)
                elif status == 429:
                    error = ToolError(f"{service}: 요청이 너무 많습니다 (429).", retryable=True)
                    retry_after = response.headers.get("retry-after", "")
                    if retry_after.isdigit():
                        wait = min(int(retry_after), 10)
                else:
                    raise ToolError(f"{service}: 요청 실패 {status} ({_error_code(response)}).")
            if attempt < attempts:
                await asyncio.sleep(wait)
    raise error


def read_json(response: httpx.Response, service: str, *, write: bool) -> dict:
    try:
        data = response.json()
    except ValueError:
        data = None
    if isinstance(data, dict):
        return data
    if write:
        raise OutcomeUnknown(f"{service}: 응답을 해석할 수 없어 쓰기 결과를 알 수 없습니다.")
    raise ToolError(f"{service}: 응답을 해석할 수 없습니다.", retryable=True)


def _error_code(response: httpx.Response) -> str:
    try:
        data = response.json()
        error = data.get("code") or data.get("error")
    except (ValueError, AttributeError):
        return "unknown"
    if isinstance(error, dict):  # Google: {"error": {"status": "PERMISSION_DENIED"}}
        error = error.get("status")
    return safe_code(error)
