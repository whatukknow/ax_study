from shared.core.logger import get_logger
from shared.core.vector_store import get_llm
from src.recommend.bm25 import get_bm25_index
from src.recommend.hybrid import hybrid_search
from src.recommend.schemas import (HybridSearchRequest, PersonalizedRequest, PersonalizedResult,
                                   Recommendation, RerankOutput, RewrittenQueryOutput)

logger = get_logger(__name__)

REWRITE_PROMPT = """당신은 쇼핑 검색 질의 변환기입니다. 고객 활동 로그를 보고 두 질의로 분리하세요.
- keyword_query: 모델코드·브랜드·스펙 키워드 위주(BM25용, 공백 구분)
- semantic_query: 의도를 담은 자연어 한 문장(임베딩용)

최근 검색어: {searches}
클릭한 상품: {clicked}
예산 상한: {budget}
추가 요구사항: {requirement}"""

RERANK_PROMPT = """아래 후보 상품을 고객 요구에 맞게 재정렬하세요 (1단계: 적합도 점수, 2단계: 동일 라인업 파생 모델의
CPU/GPU/RAM을 요구조건과 교차 대조해 가장 부합하는 모델을 1위로).
각 항목: candidate_index(후보 번호), one_line_spec(CPU/GPU/RAM/저장소만 1줄로 압축), reason(고객의 최근 검색어·클릭·예산을 구체적으로 언급한 추천 사유).
후보에 없는 index는 쓰지 말고 최대 {top_k}개만 반환하세요.

고객 활동: 검색={searches} / 클릭={clicked} / 예산={budget} / 요구={requirement}

후보:
{candidates}"""


def _fallback_spec(p: dict) -> str:
    s = p["specs"]
    keys = [k for k in ("cpu", "gpu", "ram_gb", "storage_gb", "display") if k in s]
    return " / ".join(f"{s[k]}" if k in ("cpu", "gpu", "display") else f"{k.split('_')[0].upper()} {s[k]}" for k in keys) or p["name"]


def personalize(req: PersonalizedRequest) -> PersonalizedResult:
    act = req.activity
    index = get_bm25_index()
    by_id = {p["id"]: p for p in index.products}
    clicked = [by_id[c]["name"] for c in act.clicked_product_ids if c in by_id]
    ctx = dict(searches=act.recent_searches or "없음", clicked=clicked or "없음",
               budget=act.budget_max or "제한 없음", requirement=req.requirement or "없음")

    llm = get_llm()
    rewritten: RewrittenQueryOutput = llm.with_structured_output(RewrittenQueryOutput).invoke(
        REWRITE_PROMPT.format(**ctx))

    hits = hybrid_search(
        HybridSearchRequest(query=rewritten.semantic_query, top_k=8, category=act.category,
                            max_price=act.budget_max),
        keyword_query=rewritten.keyword_query, semantic_query=rewritten.semantic_query)
    if not hits:
        return PersonalizedResult(keyword_query=rewritten.keyword_query,
                                  semantic_query=rewritten.semantic_query, recommendations=[])

    cand_text = "\n".join(
        f"[{i}] {h.name} | {h.price:,}원 | " + ", ".join(f"{k}={v}" for k, v in h.specs.items())
        + f" | 리뷰: {by_id[h.product_id].get('review_summary', '')}" for i, h in enumerate(hits))
    rr: RerankOutput = llm.with_structured_output(RerankOutput).invoke(
        RERANK_PROMPT.format(top_k=req.top_k, candidates=cand_text, **ctx))

    recs, seen = [], set()
    for item in rr.ranked:
        if not (0 <= item.candidate_index < len(hits)) or item.candidate_index in seen:
            logger.warning("잘못된/중복 candidate_index 무시: %s", item.candidate_index)
            continue
        seen.add(item.candidate_index)
        h = hits[item.candidate_index]
        recs.append(Recommendation(rank=len(recs) + 1, product_id=h.product_id, name=h.name,
                                   model_code=h.model_code, price=h.price,
                                   one_line_spec=item.one_line_spec or _fallback_spec(by_id[h.product_id]),
                                   reason=item.reason))
        if len(recs) >= req.top_k:
            break
    return PersonalizedResult(keyword_query=rewritten.keyword_query,
                              semantic_query=rewritten.semantic_query, recommendations=recs)
