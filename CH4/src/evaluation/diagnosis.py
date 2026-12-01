"""지표 조합 기반 실패 원인 판별 + 엔지니어링 처방전."""
import math

from src.evaluation.schemas import Diagnosis

THRESHOLDS = {"context_precision": 0.6, "context_recall": 0.6, "faithfulness": 0.7, "answer_relevancy": 0.7}


def _low(scores: dict, key: str) -> bool:
    v = scores.get(key)
    return v is not None and not math.isnan(v) and v < THRESHOLDS[key]


def diagnose(scores: dict[str, float | None]) -> Diagnosis:
    reasons, rx = [], []
    if all(scores.get(k) is None or math.isnan(scores[k]) for k in THRESHOLDS):
        return Diagnosis(
            failure_type="EVALUATION_ERROR",
            reasons=["모든 지표가 결측(NaN): 평가 LLM 호출 실패 가능성"],
            prescription=["서버 로그의 ragas.executor 오류 확인", "LLM/임베딩 접근 권한 및 모델 파라미터 점검"],
        )
    low_recall = _low(scores, "context_recall")
    low_prec = _low(scores, "context_precision")
    low_faith = _low(scores, "faithfulness")
    low_rel = _low(scores, "answer_relevancy")

    if low_recall:
        reasons.append(f"context_recall {scores['context_recall']:.2f} < {THRESHOLDS['context_recall']}: 정답 근거가 1차 검색에서 누락됨")
        rx += ["BM25 가중치를 높여 모델코드/키워드 매칭 강화", "카테고리·예산 등 메타데이터 Pre-filtering 적용", "top_k 확대 및 청킹/문서 구성 점검"]
    if low_prec:
        reasons.append(f"context_precision {scores['context_precision']:.2f} < {THRESHOLDS['context_precision']}: 관련 문서가 하위 순위로 밀림")
        rx += ["2단계 Re-ranking(LLM/Cross-encoder) 도입", "RRF 가중치 및 상위 k 재조정"]
    if low_faith:
        reasons.append(f"faithfulness {scores['faithfulness']:.2f} < {THRESHOLDS['faithfulness']}: 문맥에 없는 내용을 답변(환각)")
        rx += ["시스템 프롬프트에 '문맥 외 추측 금지' 제약 추가", "with_structured_output 스키마로 근거 인용 강제"]
    if low_rel:
        reasons.append(f"answer_relevancy {scores['answer_relevancy']:.2f} < {THRESHOLDS['answer_relevancy']}: 질문과 답변의 관련성 낮음")
        rx += ["질의 변환(Query Rewrite) 적용", "답변 형식/질문 의도 반영 프롬프트 개선"]

    if low_recall:
        ftype = "RETRIEVAL_FAILURE"
    elif low_prec:
        ftype = "RANKING_FAILURE"
    elif low_faith:
        ftype = "HALLUCINATION"
    elif low_rel:
        ftype = "ANSWER_OFF_TOPIC"
    else:
        ftype = "PASS"
        reasons.append("모든 지표가 임계치 이상")
    return Diagnosis(failure_type=ftype, reasons=reasons, prescription=list(dict.fromkeys(rx)))
