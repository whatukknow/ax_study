"""모드별(vector_only / hybrid_rerank) 검색 문맥 + 답변 수집기."""
import re
from functools import lru_cache

from langchain_core.documents import Document
from pydantic import BaseModel
from rank_bm25 import BM25Okapi

from shared.core.config import settings
from shared.core.logger import get_logger
from shared.core.vector_store import get_llm, get_vector_store
from src.evaluation.golden_qa import load_products
from src.evaluation.schemas import GoldenQA, Mode

logger = get_logger(__name__)

ANSWER_PROMPT = (
    "당신은 상품 카탈로그 QA 어시스턴트입니다. 아래 [문맥]에 있는 정보만 사용해 한국어로 간결히 답하세요. "
    "문맥에 근거가 없으면 '알 수 없습니다'라고 답하세요.\n\n[문맥]\n{context}\n\n[질문]\n{question}"
)


def tokenize(text: str) -> list[str]:
    """모델코드(16ZD90SP-KR0193)는 전체 + 하이픈 분리 토큰을 모두 생성."""
    text = text.lower()
    tokens: list[str] = []
    for w in re.findall(r"[0-9a-z가-힣]+(?:-[0-9a-z]+)*", text):
        tokens.append(w)
        if "-" in w:
            tokens.extend(w.split("-"))
    return tokens


def _product_doc_text(p: dict) -> str:
    return f"{p['name']} | {p['model_code']} | 가격 {p['price']}원 | {p['description']}"


class _Bm25Index(BaseModel):
    model_config = {"arbitrary_types_allowed": True}
    bm25: BM25Okapi
    products: list[dict]


@lru_cache
def _bm25_index() -> _Bm25Index:
    products = load_products()
    return _Bm25Index(bm25=BM25Okapi([tokenize(_product_doc_text(p)) for p in products]), products=products)


def _vector_search(query: str, k: int) -> list[tuple[str, str]]:
    """(product_id, text) 리스트. 코사인 유사도 상위 k."""
    store = get_vector_store(settings.product_collection)
    docs: list[Document] = store.similarity_search(query, k=k)
    return [(d.metadata.get("id") or d.metadata.get("product_id", ""), d.page_content) for d in docs]


def _bm25_search(query: str, k: int) -> list[tuple[str, str]]:
    idx = _bm25_index()
    scores = idx.bm25.get_scores(tokenize(query))
    order = sorted(range(len(scores)), key=lambda i: scores[i], reverse=True)[:k]
    return [(idx.products[i]["id"], _product_doc_text(idx.products[i])) for i in order if scores[i] > 0]


def _rrf(rank_lists: list[list[tuple[str, str]]], weights: list[float], k: int = 60) -> list[tuple[str, str]]:
    score: dict[str, float] = {}
    text: dict[str, str] = {}
    for ranks, w in zip(rank_lists, weights):
        for r, (pid, t) in enumerate(ranks, 1):
            score[pid] = score.get(pid, 0.0) + w / (k + r)
            text.setdefault(pid, t)
    return [(pid, text[pid]) for pid in sorted(score, key=score.get, reverse=True)]


def retrieve(question: str, mode: Mode, top_k: int) -> list[str]:
    if mode == "vector_only":
        return [t for _, t in _vector_search(question, top_k)]
    # hybrid_rerank: BM25(가중치 1.2) + 벡터(1.0) RRF 후 상위 후보를 모델코드 매칭으로 2단계 재정렬
    fused = _rrf([_vector_search(question, top_k * 3), _bm25_search(question, top_k * 3)], [1.0, 1.2])
    codes = {c.lower() for c in re.findall(r"[0-9A-Za-z]+(?:-[0-9A-Za-z]+)+", question)}
    fused.sort(key=lambda x: 0 if any(c in x[1].lower() for c in codes) else 1)  # stable: RRF 순서 유지
    return [t for _, t in fused[:top_k]]


def generate_answer(question: str, contexts: list[str]) -> str:
    prompt = ANSWER_PROMPT.format(context="\n".join(f"- {c}" for c in contexts), question=question)
    return str(get_llm().invoke(prompt).content).strip()


def collect(qa_items: list[GoldenQA], mode: Mode, top_k: int) -> list[dict]:
    rows = []
    for qa in qa_items:
        contexts = retrieve(qa.question, mode, top_k)
        answer = generate_answer(qa.question, contexts)
        rows.append({"qa": qa, "contexts": contexts, "answer": answer})
        logger.info("[%s] %s collected (%d contexts)", mode, qa.id, len(contexts))
    return rows
