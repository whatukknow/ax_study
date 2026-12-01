import asyncio

from fastapi import APIRouter

from shared.core.schemas import APIResponse
from src.chatbot import service
from src.chatbot.schemas import (
    AskRequest,
    AskResponse,
    ChunkPreviewRequest,
    ChunkPreviewResponse,
    IndexRequest,
    IndexResponse,
)

router = APIRouter(prefix="/v1/chatbot", tags=["chatbot"])


@router.post("/chunks/preview", response_model=APIResponse[ChunkPreviewResponse])
async def chunks_preview(req: ChunkPreviewRequest):
    data = await asyncio.to_thread(
        service.preview_chunks, req.filename, req.small_chunk_size, req.large_chunk_size, req.chunk_overlap
    )
    return APIResponse.ok(data)


@router.post("/documents/index", response_model=APIResponse[IndexResponse])
async def documents_index(req: IndexRequest | None = None):
    req = req or IndexRequest()
    data = await asyncio.to_thread(service.index_documents, req.chunk_size, req.chunk_overlap)
    return APIResponse.ok(data)


@router.post("/ask", response_model=APIResponse[AskResponse])
async def ask(req: AskRequest):
    data = await asyncio.to_thread(
        service.ask, req.question, req.department, req.top_k, req.score_threshold
    )
    return APIResponse.ok(data)
