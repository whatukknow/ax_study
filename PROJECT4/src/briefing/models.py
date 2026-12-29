"""모듈 사이의 계약. 이 파일은 임의로 바꾸지 않는다."""
from datetime import datetime
from enum import StrEnum

from pydantic import BaseModel, Field


class RunStatus(StrEnum):
    RECEIVED = "RECEIVED"
    VALIDATED = "VALIDATED"
    PLANNED = "PLANNED"
    WAITING_APPROVAL = "WAITING_APPROVAL"
    EXECUTING = "EXECUTING"
    SUCCEEDED = "SUCCEEDED"
    REJECTED = "REJECTED"
    FAILED = "FAILED"
    COMPENSATING = "COMPENSATING"
    COMPENSATED = "COMPENSATED"
    MANUAL_REQUIRED = "MANUAL_REQUIRED"


class Category(StrEnum):
    MACRO = "MACRO"        # 거시경제: 국가 정책, 통화정책, 환율
    LISTED = "LISTED"      # 상장기업 (산업별)
    UNLISTED = "UNLISTED"  # 비상장기업


class Evidence(StrEnum):
    OFFICIAL = "OFFICIAL"  # 정부·중앙은행 등 공식 발표
    MULTI = "MULTI"        # 서로 다른 매체 2곳 이상
    SINGLE = "SINGLE"      # 매체 1곳


class Article(BaseModel):
    id: str                 # url의 sha256 앞 16자리
    source: str             # 매체/기관 이름
    official: bool = False  # 공식 기관 발표 여부
    title: str
    url: str
    summary: str = ""       # RSS가 준 요약(전문 아님)
    published_at: datetime | None = None


class BriefItem(BaseModel):
    category: Category
    sector: str = ""                 # 산업(상장/비상장) 또는 주제(거시: 통화정책 등)
    headline: str
    summary: str
    market_note: str = ""            # 금리·환율·주가 영향 시나리오(교육용, 매매 추천 금지)
    evidence: Evidence
    sources: list[str]               # 기사 URL
    article_ids: list[str]
    watch_hits: list[str] = Field(default_factory=list)  # 관심 키워드


class Briefing(BaseModel):
    date: str                        # YYYY-MM-DD (KST)
    items: list[BriefItem]
    collected: int = 0
    dropped: dict[str, int] = Field(default_factory=dict)  # 제외 사유별 건수
    source_errors: list[str] = Field(default_factory=list)


class ExternalRef(BaseModel):
    id: str
    url: str = ""


class Decision(BaseModel):
    action: str        # "APPROVE" | "REJECT"
    approver_id: str
    comment: str = ""
