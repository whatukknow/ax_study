"""FastAPI 앱. 로컬(127.0.0.1) 전용이다. --host 0.0.0.0 으로 열지 않는다.

실행(Windows + Postgres):
  uv run uvicorn briefing.app:app --app-dir src --host 127.0.0.1 --port 8000 --loop asyncio:SelectorEventLoop
"""
import asyncio
import hmac
import logging
from contextlib import asynccontextmanager
from typing import Literal

from fastapi import APIRouter, Depends, FastAPI, Header, HTTPException, Request
from fastapi.exception_handlers import request_validation_exception_handler
from fastapi.exceptions import RequestValidationError
from fastapi.responses import HTMLResponse
from langgraph.checkpoint.memory import MemorySaver
from pydantic import BaseModel, ConfigDict, Field

from briefing.config import ROOT, env
from briefing.flow.audit import AuditLog
from briefing.flow.faults import TAG, BrokenLLM, FaultyStep, parse_faults
from briefing.flow.graph import Flow
from briefing.flow.review_page import PAGE
from briefing.flow.service import Conflict, NotFound, RunService, parse_time, scheduler
from briefing.flow.store import Store

log = logging.getLogger("briefing")
router = APIRouter()


def default_collect(llm_factory=None):
    """실제 수집기 연결. A 모듈은 호출할 때 import한다."""
    async def collect(date: str):
        from briefing.collect.pipeline import build_briefing, make_llm

        keywords = [word.strip() for word in env("WATCH_KEYWORDS").split(",") if word.strip()]
        from briefing.analysis import recent_history
        from briefing.collect.market import market_lines
        from briefing.collect.openapi import dart_filings, release_calendar

        llm = (llm_factory or make_llm)()
        return await build_briefing(date, llm=llm, watch_keywords=keywords,
                                    analyst=llm, market=market_lines, history=recent_history(date),
                                    log_path=ROOT / "logs" / "screening.jsonl",
                                    calendar_path=ROOT / "calendar.csv",
                                    filings=dart_filings, releases=release_calendar)

    return collect


def default_steps():
    from briefing.tools.factory import build_steps

    return build_steps()


def targets() -> dict[str, str]:
    """승인 화면에 보여 줄 쓰기 대상(비밀값 아님)."""
    return {
        "sheets": f"Google Sheets {env('GOOGLE_SHEET_ID', '(미설정)')} / 탭 {env('GOOGLE_SHEET_TAB', 'ledger')}(실행 1행)·{env('GOOGLE_SHEET_ARTICLES_TAB', 'articles')}(기사별 1행)",
        "notion": f"Notion 상위 페이지 {env('NOTION_PARENT_PAGE_ID', '(미설정)')}",
        "slack": f"Slack 채널 {env('SLACK_CHANNEL_ID', '(미설정)')}",
    }


@asynccontextmanager
async def open_checkpointer():
    url = env("DATABASE_URL")
    if not url:
        log.warning("DATABASE_URL이 없어 MemorySaver를 씁니다. 서버를 끄면 승인 대기가 사라집니다.")
        yield MemorySaver()
        return
    from langgraph.checkpoint.postgres.aio import AsyncPostgresSaver
    from psycopg.rows import dict_row
    from psycopg_pool import AsyncConnectionPool

    async with AsyncConnectionPool(url, open=False, max_size=5, kwargs={
            "autocommit": True, "prepare_threshold": 0, "row_factory": dict_row}) as pool:
        await pool.wait(timeout=10)
        saver = AsyncPostgresSaver(pool)
        await saver.setup()
        yield saver


@asynccontextmanager
async def open_checkpointer_or(checkpointer):
    if checkpointer is not None:
        yield checkpointer
        return
    async with open_checkpointer() as saver:
        yield saver


def create_app(*, collect=None, steps=None, checkpointer=None, data_dir=None,
               schedule_time: str | None = None, retry_delay: float = 1.0) -> FastAPI:
    """인자를 주면 테스트용 가짜를 쓰고, 없으면 실제 설정을 쓴다."""

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        faults = parse_faults(env("FAULT"))
        run_collect = collect or default_collect(BrokenLLM if "bad_llm" in faults else None)
        if collect and "bad_llm" in faults:  # 가짜 수집기를 넣은 시험
            async def run_collect(date: str):
                raise ValueError(f"{TAG} bad_llm: LLM 구조화 출력 검증 실패")
        run_steps = steps if steps is not None else default_steps()
        if faults:
            run_steps = [FaultyStep(step, faults) for step in run_steps]

        audit = AuditLog((data_dir or ROOT) / "logs" / "audit.jsonl")
        if faults:
            audit.write("startup", result=f"{TAG} {sorted(faults)}")
        time_text = env("SCHEDULE_TIME") if schedule_time is None else schedule_time
        if time_text:
            parse_time(time_text)  # 형식이 틀리면 시작할 때 알려 준다

        async with open_checkpointer_or(checkpointer) as saver:
            flow = Flow(run_collect, run_steps, Store((data_dir or ROOT) / "data" / "briefing.db"), audit,
                        targets=targets(), retry_delay=retry_delay)
            app.state.service = RunService(flow, saver)
            await app.state.service.recover()
            task = asyncio.create_task(scheduler(app.state.service, time_text)) if time_text else None
            try:
                yield
            finally:
                if task:
                    task.cancel()

    app = FastAPI(title="금융 브리핑 오케스트레이션", lifespan=lifespan)
    app.include_router(router)
    app.add_exception_handler(RequestValidationError, reject_invalid_input)
    return app


async def reject_invalid_input(request: Request, error: RequestValidationError):
    """잘못된 입력을 거절하고 기록한다. 입력 값 자체는 남기지 않는다."""
    fields = sorted({".".join(str(part) for part in item["loc"]) for item in error.errors()})
    request.app.state.service.audit.write(
        "input", operation=f"{request.method} {request.url.path}"[:200], result="rejected",
        fields=fields[:10])
    return await request_validation_exception_handler(request, error)


# ---------- API ----------
def require_token(request: Request, x_approver_token: str = Header(default="")) -> str:
    """토큰을 확인하고 서버 설정의 승인자 ID를 돌려준다."""
    expected = env("APPROVER_TOKEN")
    if not expected:
        raise HTTPException(503, "APPROVER_TOKEN이 설정되지 않아 요청을 받지 않습니다.")
    if not hmac.compare_digest(x_approver_token.encode(), expected.encode()):
        request.app.state.service.audit.write(
            "auth", operation=f"{request.method} {request.url.path}"[:200], result="unauthorized")
        raise HTTPException(401, "승인 토큰이 올바르지 않습니다.")
    return env("APPROVER_ID", "student")


class TriggerBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    slot: str = Field(default="", pattern=r"^[A-Za-z0-9_-]{0,20}$")


class ApprovalBody(BaseModel):
    model_config = ConfigDict(extra="forbid")  # approver_id를 본문으로 받지 않는다
    action: Literal["APPROVE", "REJECT"]
    comment: str = Field(default="", max_length=500)


@router.post("/v1/runs")
async def create_run(request: Request, body: TriggerBody | None = None, _: str = Depends(require_token)):
    return await request.app.state.service.start(slot=body.slot if body else "")


@router.get("/v1/runs")
async def list_runs(request: Request, _: str = Depends(require_token)):
    """승인 화면의 목록용(읽기 전용). 최근 30개, 최신 순."""
    rows = request.app.state.service.flow.store.all_runs()
    return rows[::-1][:30]


@router.get("/v1/runs/{run_id}")
async def get_run(run_id: str, request: Request, _: str = Depends(require_token)):
    try:
        return await request.app.state.service.view(run_id)
    except NotFound as error:
        raise HTTPException(404, str(error))


@router.post("/v1/runs/{run_id}/approval")
async def approve(run_id: str, body: ApprovalBody, request: Request, approver: str = Depends(require_token)):
    try:
        return await request.app.state.service.decide(run_id, body.action, approver, body.comment)
    except NotFound as error:
        raise HTTPException(404, str(error))
    except Conflict as error:
        raise HTTPException(409, str(error))


@router.get("/review", response_class=HTMLResponse)
async def review():
    return HTMLResponse(PAGE, headers={
        "Content-Security-Policy": "default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; "
                                   "connect-src 'self'; frame-ancestors 'none'",
        "Cache-Control": "no-store",
    })


app = create_app()
