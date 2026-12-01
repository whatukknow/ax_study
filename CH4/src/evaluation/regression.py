import asyncio

from src.evaluation.collector import collect
from src.evaluation.diagnosis import diagnose
from src.evaluation.golden_qa import build_golden_qa
from src.evaluation.ragas_runner import average, run_ragas
from src.evaluation.schemas import METRICS, Mode, RegressionReport, RunResult, SampleResult


def _evaluate_sync(mode: Mode, top_k: int, limit: int | None) -> RunResult:
    qa_items = build_golden_qa()[:limit] if limit else build_golden_qa()
    rows = collect(qa_items, mode, top_k)
    per_sample = run_ragas(rows)
    samples = [
        SampleResult(id=r["qa"].id, query_type=r["qa"].query_type, question=r["qa"].question,
                     answer=r["answer"], contexts=r["contexts"], scores=s, diagnosis=diagnose(s))
        for r, s in zip(rows, per_sample)
    ]
    avg = average(per_sample)
    return RunResult(mode=mode, sample_count=len(samples), average=avg,
                     overall_diagnosis=diagnose(avg), samples=samples)


async def evaluate_mode(mode: Mode, top_k: int, limit: int | None) -> RunResult:
    return await asyncio.to_thread(_evaluate_sync, mode, top_k, limit)


REGRESSION_TOLERANCE = 0.1


def compare(baseline: dict, improved: dict) -> tuple[dict, float, bool]:
    delta: dict[str, float | None] = {}
    for m in METRICS:
        b, i = baseline.get(m), improved.get(m)
        delta[m] = round(i - b, 4) if b is not None and i is not None else None
    valid = [d for d in delta.values() if d is not None]
    mean_delta = round(sum(valid) / len(valid), 4) if valid else 0.0
    # 통과 기준: 평균 개선폭 > 0 이고, 어떤 지표도 허용 오차(0.1)를 넘어 하락하지 않을 것
    # 결측(None) 지표가 하나라도 있으면 검증 불충분으로 간주해 통과시키지 않는다
    passed = len(valid) == len(METRICS) and mean_delta > 0 and all(d >= -REGRESSION_TOLERANCE for d in valid)
    return delta, mean_delta, passed


async def run_regression(top_k: int, limit: int | None) -> RegressionReport:
    # RAGAS 는 이벤트 루프를 공유하므로 동시 실행하면 'bound to a different event loop' 오류가 난다 → 순차 실행
    base = await evaluate_mode("vector_only", top_k, limit)
    imp = await evaluate_mode("hybrid_rerank", top_k, limit)
    delta, mean_delta, passed = compare(base.average, imp.average)
    return RegressionReport(
        baseline_vector_only=base.average, improved_hybrid_rerank=imp.average,
        improvement_delta=delta, mean_delta=mean_delta, regression_passed=passed,
        baseline_diagnosis=base.overall_diagnosis, improved_diagnosis=imp.overall_diagnosis)
