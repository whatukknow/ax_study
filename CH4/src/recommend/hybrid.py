from shared.core.config import settings
from shared.core.logger import get_logger
from shared.core.vector_store import get_raw_db_connection, get_vector_store
from src.recommend.bm25 import get_bm25_index, load_catalog, product_text
from src.recommend.schemas import (CatalogSyncResult, HybridSearchRequest, KoreanProductMetadata,
                                   ProductHit)

logger = get_logger(__name__)
BATCH_SIZE = 100


def _fetch_existing_ids() -> set[str]:
    conn = get_raw_db_connection()
    try:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT e.cmetadata->>'product_id' FROM langchain_pg_embedding e "
                "JOIN langchain_pg_collection c ON e.collection_id = c.uuid WHERE c.name = %s",
                (settings.product_collection,),
            )
            return {r[0] for r in cur.fetchall() if r[0]}
    finally:
        conn.close()


def sync_catalog() -> CatalogSyncResult:
    from langchain_core.documents import Document

    products = load_catalog()
    existing = _fetch_existing_ids()
    new = [p for p in products if p["id"] not in existing]
    store = get_vector_store(settings.product_collection)
    batches = 0
    for i in range(0, len(new), BATCH_SIZE):
        chunk = new[i:i + BATCH_SIZE]
        docs = [
            Document(
                page_content=product_text(p),
                metadata=KoreanProductMetadata(
                    product_id=p["id"], name=p["name"], brand=p["brand"], category=p["category"],
                    model_code=p["model_code"], price=p["price"], specs=p["specs"],
                    review_summary=p.get("review_summary", ""),
                ).model_dump(),
            ) for p in chunk
        ]
        store.add_documents(docs, ids=[p["id"] for p in chunk])
        batches += 1
        logger.info("배치 %d 적재 완료 (%d건)", batches, len(chunk))
    skipped = len(products) - len(new)
    logger.info("카탈로그 동기화: total=%d inserted=%d skipped=%d", len(products), len(new), skipped)
    return CatalogSyncResult(total=len(products), inserted=len(new), skipped=skipped, batches=batches)


def rrf_fuse(bm25_ids: list[str], vec_ids: list[str], w_bm25: float, w_vec: float,
             k: int = 60) -> list[tuple[str, float, int | None, int | None]]:
    """가중치 RRF: score = w_bm25/(k+rank_bm25) + w_vec/(k+rank_vec) (rank는 1부터)."""
    br = {pid: i + 1 for i, pid in enumerate(bm25_ids)}
    vr = {pid: i + 1 for i, pid in enumerate(vec_ids)}
    fused = []
    for pid in set(br) | set(vr):
        s = (w_bm25 / (k + br[pid]) if pid in br else 0.0) + (w_vec / (k + vr[pid]) if pid in vr else 0.0)
        fused.append((pid, s, br.get(pid), vr.get(pid)))
    fused.sort(key=lambda x: x[1], reverse=True)
    return fused


def hybrid_search(req: HybridSearchRequest, keyword_query: str | None = None,
                  semantic_query: str | None = None) -> list[ProductHit]:
    index = get_bm25_index()
    by_id = {p["id"]: p for p in index.products}
    pool = max(req.top_k * 5, 20)

    bm = index.search(keyword_query or req.query, req.category, req.max_price, limit=pool)
    bm_ids = [p["id"] for p, _ in bm]

    flt: dict = {}
    if req.category:
        flt["category"] = {"$eq": req.category}
    if req.max_price is not None:
        flt["price"] = {"$lte": req.max_price}
    store = get_vector_store(settings.product_collection)
    vec_docs = store.similarity_search(semantic_query or req.query, k=pool, filter=flt or None)
    vec_ids = [d.metadata["product_id"] for d in vec_docs]

    hits = []
    for pid, score, br, vr in rrf_fuse(bm_ids, vec_ids, req.bm25_weight, req.vector_weight, req.rrf_k)[:req.top_k]:
        p = by_id.get(pid)
        if not p:
            continue
        hits.append(ProductHit(product_id=pid, name=p["name"], model_code=p["model_code"],
                               category=p["category"], price=p["price"], specs=p["specs"],
                               rrf_score=round(score, 6), bm25_rank=br, vector_rank=vr))
    return hits
