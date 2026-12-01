import hashlib
import json

from langchain_core.documents import Document
from langchain_text_splitters import RecursiveCharacterTextSplitter

from shared.core.config import settings
from shared.core.exceptions import BadRequestError, NotFoundError
from shared.core.logger import get_logger
from shared.core.vector_store import get_llm, get_raw_db_connection, get_vector_store
from src.chatbot.schemas import (
    AskResponse,
    ChunkPreviewResponse,
    ChunkStrategyResult,
    CitedAnswerOutput,
    IndexResponse,
    PolicyMetadata,
    Source,
)

logger = get_logger(__name__)

SEPARATORS = ["\n\n", "\n", ". ", " ", ""]
NO_ANSWER = "죄송합니다. 제공된 사내 규정에서 해당 질문에 대한 근거를 찾을 수 없습니다. 담당 부서에 문의해 주세요."


def _policy_dir():
    return settings.data_dir / "policies"


def _splitter(size: int, overlap: int) -> RecursiveCharacterTextSplitter:
    return RecursiveCharacterTextSplitter(
        chunk_size=size, chunk_overlap=min(overlap, size - 1), separators=SEPARATORS
    )


def _read_policy(filename: str) -> str:
    p = _policy_dir() / filename
    if not p.exists() or p.suffix != ".txt" or p.parent != _policy_dir():
        raise NotFoundError(f"규정 파일을 찾을 수 없습니다: {filename}")
    return p.read_text(encoding="utf-8")


def preview_chunks(filename: str, small: int, large: int, overlap: int) -> ChunkPreviewResponse:
    if small >= large:
        raise BadRequestError("small_chunk_size는 large_chunk_size보다 작아야 합니다.")
    text = _read_policy(filename)

    def run(size: int) -> ChunkStrategyResult:
        chunks = _splitter(size, overlap).split_text(text)
        return ChunkStrategyResult(chunk_size=size, chunk_count=len(chunks), samples=chunks[:3])

    return ChunkPreviewResponse(filename=filename, small=run(small), large=run(large))


def _sha256(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _fetch_existing_hashes(collection_name: str) -> set[str]:
    sql = """
        SELECT e.cmetadata->>'content_hash'
        FROM langchain_pg_embedding e
        JOIN langchain_pg_collection c ON e.collection_id = c.uuid
        WHERE c.name = %s AND e.cmetadata->>'content_hash' IS NOT NULL
    """
    conn = get_raw_db_connection()
    try:
        with conn.cursor() as cur:
            cur.execute(sql, (collection_name,))
            return {r[0] for r in cur.fetchall()}
    except Exception as e:  # 테이블이 아직 없는 경우 등
        logger.warning("기존 해시 조회 실패(빈 집합으로 처리): %s", e)
        conn.rollback()
        return set()
    finally:
        conn.close()


def index_documents(chunk_size: int, overlap: int) -> IndexResponse:
    meta_path = _policy_dir() / "_meta.json"
    if not meta_path.exists():
        raise NotFoundError("data/policies/_meta.json이 없습니다.")
    meta_map = json.loads(meta_path.read_text(encoding="utf-8"))
    splitter = _splitter(chunk_size, overlap)

    docs: list[Document] = []
    ids: list[str] = []
    total = 0
    existing = _fetch_existing_hashes(settings.policy_collection)
    seen: set[tuple[str, str]] = set()
    for filename, m in meta_map.items():
        text = _read_policy(filename)
        for i, chunk in enumerate(splitter.split_text(text)):
            total += 1
            h = _sha256(chunk)
            if h in existing or (m["doc_id"], h) in seen:
                continue
            seen.add((m["doc_id"], h))
            md = PolicyMetadata(
                doc_id=m["doc_id"], title=m["title"], department=m["department"],
                chunk_index=i, content_hash=h, source=filename,
            )
            docs.append(Document(page_content=chunk, metadata=md.model_dump()))
            ids.append(f"{m['doc_id']}_{i}_{h[:8]}")

    if docs:
        get_vector_store(settings.policy_collection).add_documents(docs, ids=ids)
    logger.info("증분 인덱싱: total=%d indexed=%d skipped=%d", total, len(docs), total - len(docs))
    return IndexResponse(
        total_chunks=total, indexed_chunks=len(docs), skipped_chunks=total - len(docs), indexed_ids=ids
    )


SYSTEM_PROMPT = (
    "당신은 사내 규정 안내 챗봇입니다. 반드시 아래 [문서]에 있는 내용만 근거로 답하세요. "
    "추측하거나 문서에 없는 내용을 만들지 마세요. 답변의 각 문장 끝에 근거 문서 번호를 [1], [2] 형태로 표기하고, "
    "실제로 인용한 번호만 cited_numbers에 넣으세요. 근거가 없으면 answer에 정확히 다음 문장을 쓰고 cited_numbers는 빈 리스트로 하세요: "
    f"'{NO_ANSWER}'"
)


def ask(question: str, department: str | None, top_k: int, score_threshold: float) -> AskResponse:
    store = get_vector_store(settings.policy_collection)
    search_kwargs: dict = {"k": top_k, "score_threshold": score_threshold}
    if department:
        search_kwargs["filter"] = {"department": department}  # JSONB Pre-filtering
    retriever = store.as_retriever(search_type="similarity_score_threshold", search_kwargs=search_kwargs)
    hits = retriever.invoke(question)
    if not hits:
        return AskResponse(answer=NO_ANSWER, sources=[])

    context = "\n\n".join(f"[{i}] ({d.metadata.get('title')}) {d.page_content}" for i, d in enumerate(hits, 1))
    llm = get_llm().with_structured_output(CitedAnswerOutput)
    out: CitedAnswerOutput = llm.invoke(
        [("system", SYSTEM_PROMPT), ("human", f"[문서]\n{context}\n\n질문: {question}")]
    )

    cited = sorted({n for n in out.cited_numbers if 1 <= n <= len(hits)})
    if not cited:
        return AskResponse(answer=NO_ANSWER, sources=[])
    sources = []
    for n in cited:
        d = hits[n - 1]
        m = d.metadata
        sources.append(Source(
            number=n, doc_id=m.get("doc_id", ""), title=m.get("title", ""),
            department=m.get("department", ""), chunk_index=m.get("chunk_index", 0),
            source=m.get("source", ""), snippet=d.page_content[:80],
        ))
    return AskResponse(answer=out.answer, sources=sources)
