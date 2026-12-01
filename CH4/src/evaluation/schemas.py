from typing import Literal

from pydantic import BaseModel, Field

Mode = Literal["vector_only", "hybrid_rerank"]
METRICS = ["context_precision", "context_recall", "faithfulness", "answer_relevancy"]


class GoldenQA(BaseModel):
    id: str
    query_type: Literal["exact_keyword", "single_hop", "multi_hop"]
    question: str
    ground_truth: str
    reference_ids: list[str]


class RunRequest(BaseModel):
    mode: Mode = "vector_only"
    top_k: int = Field(5, ge=1, le=20)
    limit: int | None = Field(None, ge=1, description="평가할 Golden QA 개수 제한 (비용 절감)")


class Diagnosis(BaseModel):
    failure_type: str
    reasons: list[str]
    prescription: list[str]


class SampleResult(BaseModel):
    id: str
    query_type: str
    question: str
    answer: str
    contexts: list[str]
    scores: dict[str, float | None]
    diagnosis: Diagnosis


class RunResult(BaseModel):
    mode: Mode
    sample_count: int
    average: dict[str, float | None]
    overall_diagnosis: Diagnosis
    samples: list[SampleResult]


class RegressionRequest(BaseModel):
    top_k: int = Field(5, ge=1, le=20)
    limit: int | None = Field(None, ge=1)


class RegressionReport(BaseModel):
    baseline_vector_only: dict[str, float | None]
    improved_hybrid_rerank: dict[str, float | None]
    improvement_delta: dict[str, float | None]
    mean_delta: float
    regression_passed: bool
    baseline_diagnosis: Diagnosis
    improved_diagnosis: Diagnosis
