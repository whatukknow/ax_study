from pydantic import BaseModel, Field


class PolicyMetadata(BaseModel):
    doc_id: str
    title: str
    department: str
    chunk_index: int
    content_hash: str
    source: str


class ChunkPreviewRequest(BaseModel):
    filename: str = Field("hr_leave.txt", description="data/policies 내 파일명")
    small_chunk_size: int = Field(100, ge=20, le=2000)
    large_chunk_size: int = Field(400, ge=50, le=4000)
    chunk_overlap: int = Field(20, ge=0, le=500)


class ChunkStrategyResult(BaseModel):
    chunk_size: int
    chunk_count: int
    samples: list[str]


class ChunkPreviewResponse(BaseModel):
    filename: str
    small: ChunkStrategyResult
    large: ChunkStrategyResult


class IndexRequest(BaseModel):
    chunk_size: int = Field(200, ge=50, le=2000)
    chunk_overlap: int = Field(20, ge=0, le=500)


class IndexResponse(BaseModel):
    total_chunks: int
    indexed_chunks: int
    skipped_chunks: int
    indexed_ids: list[str]


class AskRequest(BaseModel):
    question: str = Field(..., min_length=2)
    department: str | None = Field(None, description="예: 인사팀 / 총무팀 / 보안팀")
    top_k: int = Field(4, ge=1, le=10)
    score_threshold: float = Field(0.3, ge=0.0, le=1.0)


class CitedAnswerOutput(BaseModel):
    """LLM 구조화 출력."""

    answer: str = Field(description="문장 끝에 [1], [2] 형태 인용 번호가 포함된 답변")
    cited_numbers: list[int] = Field(description="답변에서 실제 인용한 문서 번호 목록")


class Source(BaseModel):
    number: int
    doc_id: str
    title: str
    department: str
    chunk_index: int
    source: str
    snippet: str


class AskResponse(BaseModel):
    answer: str
    sources: list[Source]
