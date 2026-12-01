"""추상 인터페이스 기반 팩토리.
반환 타입은 모두 추상 타입(BaseChatModel / Embeddings / VectorStore / Protocol)이라
호출부 수정 없이 환경변수만으로 제공자·백엔드를 교체할 수 있다."""
from typing import Any, Protocol

import psycopg
from langchain_core.embeddings import Embeddings
from langchain_core.language_models import BaseChatModel
from langchain_core.vectorstores import VectorStore

from shared.core.config import settings


class DBConnection(Protocol):
    def cursor(self, *args: Any, **kwargs: Any) -> Any: ...
    def commit(self) -> None: ...
    def rollback(self) -> None: ...
    def close(self) -> None: ...


def get_llm(temperature: float | None = None) -> BaseChatModel:
    if settings.llm_provider == "openai":
        from langchain_openai import ChatOpenAI

        kwargs: dict[str, Any] = dict(
            model=settings.llm_model,
            api_key=settings.openai_api_key or None,
        )
        # reasoning_effort는 추론 모델(gpt-5*, o*)에서만 지원
        if settings.llm_model.startswith(("gpt-5", "o1", "o3", "o4")):
            kwargs["reasoning_effort"] = settings.llm_reasoning_effort
        if temperature is not None:
            kwargs["temperature"] = temperature
        return ChatOpenAI(**kwargs)
    raise ValueError(f"지원하지 않는 LLM_PROVIDER: {settings.llm_provider}")


def get_embeddings() -> Embeddings:
    if settings.embedding_provider == "openai":
        from langchain_openai import OpenAIEmbeddings

        return OpenAIEmbeddings(
            model=settings.embedding_model, api_key=settings.openai_api_key or None
        )
    raise ValueError(f"지원하지 않는 EMBEDDING_PROVIDER: {settings.embedding_provider}")


def get_vector_store(collection_name: str) -> VectorStore:
    if settings.vector_backend == "pgvector":
        from langchain_postgres import PGVector
        from langchain_postgres.vectorstores import DistanceStrategy

        return PGVector(
            embeddings=get_embeddings(),
            collection_name=collection_name,
            connection=settings.sqlalchemy_url,
            distance_strategy=DistanceStrategy.COSINE,
            use_jsonb=True,
        )
    raise ValueError(f"지원하지 않는 VECTOR_BACKEND: {settings.vector_backend}")


def get_raw_db_connection() -> DBConnection:
    return psycopg.connect(settings.psycopg_dsn)
