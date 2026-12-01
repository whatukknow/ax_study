"""전역 설정. 모든 값은 환경변수(.env)로 교체 가능."""
from functools import lru_cache
from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict

BASE_DIR = Path(__file__).resolve().parents[2]


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=BASE_DIR / ".env", extra="ignore")

    # LLM / Embedding (다형성: 환경변수로 제공자 교체)
    llm_provider: str = "openai"
    llm_model: str = "gpt-5-mini"
    llm_reasoning_effort: str = "low"
    embedding_provider: str = "openai"
    embedding_model: str = "text-embedding-3-small"
    openai_api_key: str = ""

    # Vector store backend
    vector_backend: str = "pgvector"

    # DB
    db_host: str = "localhost"
    db_port: int = 5432
    db_user: str = "postgres"
    db_password: str = "postgres"
    db_name: str = "ch4_rag"

    # Collections
    policy_collection: str = "company_policies"
    product_collection: str = "korean_products"

    # Paths
    data_dir: Path = BASE_DIR / "data"

    @property
    def sqlalchemy_url(self) -> str:
        """langchain-postgres(PGVector)용 psycopg3 접속 문자열."""
        return (
            f"postgresql+psycopg://{self.db_user}:{self.db_password}"
            f"@{self.db_host}:{self.db_port}/{self.db_name}?connect_timeout=3"
        )

    @property
    def psycopg_dsn(self) -> str:
        """raw psycopg 접속 문자열 (postgresql+psycopg:// 접두어 제거)."""
        return (
            f"postgresql://{self.db_user}:{self.db_password}"
            f"@{self.db_host}:{self.db_port}/{self.db_name}?connect_timeout=3"
        )


@lru_cache
def get_settings() -> Settings:
    return Settings()


settings = get_settings()
