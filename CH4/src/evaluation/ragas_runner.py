"""RAGAS 4대 지표 측정. langchain-community 호환성 패치(vertexai stub) 포함."""
import math
import sys
import types

# --- 호환성 패치: 일부 langchain-community 버전에는 chat_models.vertexai 가 없어 ragas import 가 실패한다 ---
try:
    from langchain_community.chat_models.vertexai import ChatVertexAI  # noqa: F401
except Exception:
    _stub = types.ModuleType("langchain_community.chat_models.vertexai")

    class ChatVertexAI:  # type: ignore[no-redef]
        pass

    _stub.ChatVertexAI = ChatVertexAI
    sys.modules["langchain_community.chat_models.vertexai"] = _stub
try:
    from langchain_community.llms import VertexAI  # noqa: F401
except Exception:
    import langchain_community.llms as _llms

    class VertexAI:  # type: ignore[no-redef]
        pass

    _llms.VertexAI = VertexAI

from datasets import Dataset  # noqa: E402
from ragas import evaluate  # noqa: E402
from ragas.embeddings import LangchainEmbeddingsWrapper  # noqa: E402
from ragas.llms import LangchainLLMWrapper  # noqa: E402
from ragas.metrics import answer_relevancy, context_precision, context_recall, faithfulness  # noqa: E402

from shared.core.vector_store import get_embeddings, get_llm  # noqa: E402
from src.evaluation.schemas import METRICS  # noqa: E402


def build_dataset(rows: list[dict]) -> Dataset:
    """ragas 0.2.x 컬럼(user_input/retrieved_contexts/response/reference) + 구버전 호환 컬럼."""
    return Dataset.from_dict({
        "user_input": [r["qa"].question for r in rows],
        "retrieved_contexts": [r["contexts"] for r in rows],
        "response": [r["answer"] for r in rows],
        "reference": [r["qa"].ground_truth for r in rows],
        "question": [r["qa"].question for r in rows],
        "contexts": [r["contexts"] for r in rows],
        "answer": [r["answer"] for r in rows],
        "ground_truth": [r["qa"].ground_truth for r in rows],
    })


def _clean(v) -> float | None:
    try:
        f = float(v)
    except (TypeError, ValueError):
        return None
    return None if math.isnan(f) else round(f, 4)


def _judge_llm():
    """RAGAS는 judge 호출 시 temperature=1e-8 을 강제로 넘기는데, 추론 모델은 기본값(1)만 허용한다.
    요청 payload 에서 temperature 를 제거하는 서브클래스로 교체해 모델 제약을 우회한다."""
    llm = get_llm()
    base = type(llm)
    if not hasattr(base, "_get_request_payload"):
        return llm

    class _NoTemperature(base):  # type: ignore[misc, valid-type]
        def _get_request_payload(self, *args, **kwargs):
            payload = super()._get_request_payload(*args, **kwargs)
            payload.pop("temperature", None)
            return payload

    llm.__class__ = _NoTemperature
    return llm


def run_ragas(rows: list[dict]) -> list[dict[str, float | None]]:
    """샘플별 4대 지표 반환. 실패/NaN 은 None 으로 처리(raise_exceptions=False)."""
    result = evaluate(
        build_dataset(rows),
        metrics=[context_precision, context_recall, faithfulness, answer_relevancy],
        llm=LangchainLLMWrapper(_judge_llm()),
        embeddings=LangchainEmbeddingsWrapper(get_embeddings()),
        raise_exceptions=False,
    )
    df = result.to_pandas()
    return [{m: _clean(df.iloc[i].get(m)) for m in METRICS} for i in range(len(rows))]


def average(per_sample: list[dict[str, float | None]]) -> dict[str, float | None]:
    out: dict[str, float | None] = {}
    for m in METRICS:
        vals = [s[m] for s in per_sample if s.get(m) is not None]
        out[m] = round(sum(vals) / len(vals), 4) if vals else None
    return out
