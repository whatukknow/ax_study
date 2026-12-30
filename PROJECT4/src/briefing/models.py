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
    DEAL = "DEAL"          # 금융권 단건: PEF·M&A·인사·규제
    REALESTATE = "REALESTATE"  # 부동산


class Evidence(StrEnum):
    OFFICIAL = "OFFICIAL"  # 정부·중앙은행 등 공식 발표
    MULTI = "MULTI"        # 서로 다른 매체 2곳 이상
    SINGLE = "SINGLE"      # 매체 1곳


class Article(BaseModel):
    id: str                 # url의 sha256 앞 16자리
    source: str             # 매체/기관 이름
    official: bool = False  # 공식 기관 발표 여부
    group: str = "경제"      # 출처 묶음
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
    score: int = 0                   # 선별 점수 (상한을 넘으면 낮은 것부터 뺀다)
    reason: str = ""                 # 채택 사유 한 줄


class Claim(BaseModel):
    text: str
    confidence: str = "낮음"          # 높음 | 중간 | 낮음
    sources: list[str] = Field(default_factory=list)


class SectorView(BaseModel):
    sector: str
    for_more: str = ""               # 비중을 늘릴 재료
    for_less: str = ""               # 반대 근거
    so_what: str = ""                # 그래서 뭐가 달라지나
    confidence: str = "낮음"
    sources: list[str] = Field(default_factory=list)


class Insight(BaseModel):
    thesis: Claim
    money_flow: list[Claim] = Field(default_factory=list)
    sectors: list[SectorView] = Field(default_factory=list)
    unlisted: list[Claim] = Field(default_factory=list)
    risks: list[Claim] = Field(default_factory=list)
    checklist: list[Claim] = Field(default_factory=list)


class Event(BaseModel):
    date: str                        # YYYY-MM-DD
    title: str
    sector: str = ""
    sources: list[str] = Field(default_factory=list)


class Briefing(BaseModel):
    date: str                        # YYYY-MM-DD (KST)
    items: list[BriefItem]
    collected: int = 0
    dropped: dict[str, int] = Field(default_factory=dict)  # 제외 사유별 건수
    source_errors: list[str] = Field(default_factory=list)
    market: list[str] = Field(default_factory=list)      # 시장 수치 (기준일 포함)
    events: list[Event] = Field(default_factory=list)    # 앞으로의 일정
    filings: list[Event] = Field(default_factory=list)   # 상장사 주요 공시(DART)
    insight: Insight | None = None


class ExternalRef(BaseModel):
    id: str
    url: str = ""


class Decision(BaseModel):
    action: str        # "APPROVE" | "REJECT"
    approver_id: str
    comment: str = ""
