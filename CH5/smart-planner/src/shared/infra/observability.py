from langfuse.langchain import CallbackHandler
from shared.core import config  # noqa: F401  (.env 로드 보장)

class ObservabilityManager:
    @staticmethod
    def get_langfuse_handler() -> CallbackHandler:
        """
        최신 Langfuse SDK 기준 콜백 핸들러 반환.
        LANGFUSE_PUBLIC_KEY, LANGFUSE_SECRET_KEY, LANGFUSE_BASE_URL는
        .env(os.environ)에서 라이브러리가 자동 로드합니다.
        """
        return CallbackHandler()
