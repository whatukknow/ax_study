from pydantic import BaseModel, Field


class KoreanProductMetadata(BaseModel):
    product_id: str
    name: str
    brand: str
    category: str
    model_code: str
    price: int
    specs: dict = Field(default_factory=dict)
    review_summary: str = ""


class CatalogSyncResult(BaseModel):
    total: int
    inserted: int
    skipped: int
    batches: int


class HybridSearchRequest(BaseModel):
    query: str = Field(min_length=1)
    top_k: int = Field(5, ge=1, le=50)
    category: str | None = None
    max_price: int | None = Field(None, ge=0)
    bm25_weight: float = Field(1.0, ge=0)
    vector_weight: float = Field(1.0, ge=0)
    rrf_k: int = Field(60, ge=1)


class ProductHit(BaseModel):
    product_id: str
    name: str
    model_code: str
    category: str
    price: int
    specs: dict = Field(default_factory=dict)
    rrf_score: float
    bm25_rank: int | None = None
    vector_rank: int | None = None


class HybridSearchResult(BaseModel):
    query: str
    results: list[ProductHit]


class UserActivityLog(BaseModel):
    recent_searches: list[str] = Field(default_factory=list)
    clicked_product_ids: list[str] = Field(default_factory=list)
    budget_max: int | None = Field(None, ge=0)
    category: str | None = None


class PersonalizedRequest(BaseModel):
    activity: UserActivityLog
    requirement: str = ""
    top_k: int = Field(3, ge=1, le=10)


class RewrittenQueryOutput(BaseModel):
    keyword_query: str = Field(description="BM25용 키워드/모델코드 중심 질의")
    semantic_query: str = Field(description="임베딩용 자연어 의미 질의")


class RerankItem(BaseModel):
    candidate_index: int = Field(description="후보 목록의 인덱스(0부터)")
    one_line_spec: str = Field(description="CPU/GPU/RAM 등 핵심 하드웨어 1줄 요약")
    reason: str = Field(description="사용자 활동 로그(검색/클릭/예산)와 연결된 추천 사유")


class RerankOutput(BaseModel):
    ranked: list[RerankItem]


class Recommendation(BaseModel):
    rank: int
    product_id: str
    name: str
    model_code: str
    price: int
    one_line_spec: str
    reason: str


class PersonalizedResult(BaseModel):
    keyword_query: str
    semantic_query: str
    recommendations: list[Recommendation]
