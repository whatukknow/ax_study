from contextlib import asynccontextmanager

from fastapi import FastAPI

from shared.core.exception_handlers import register_exception_handlers
from shared.core.logger import get_logger, setup_logging
from shared.core.schemas import APIResponse
from src.bootstrap import ensure_sample_files, init_collections
from src.chatbot.router import router as chatbot_router
from src.evaluation.router import router as evaluation_router
from src.recommend.router import router as recommend_router

setup_logging()
logger = get_logger("lifespan")


@asynccontextmanager
async def lifespan(app: FastAPI):
    logger.info("=== 서버 시작: lifespan 초기화 ===")
    ensure_sample_files()
    init_collections()
    logger.info("=== 초기화 완료: 요청 수신 준비 ===")
    yield
    logger.info("=== 서버 종료 ===")


app = FastAPI(title="CH4 RAG System", version="0.1.0", lifespan=lifespan)
register_exception_handlers(app)
app.include_router(chatbot_router)
app.include_router(recommend_router)
app.include_router(evaluation_router)


@app.get("/health", response_model=APIResponse[dict])
async def health():
    return APIResponse.ok({"status": "ok"})
