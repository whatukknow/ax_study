import logging
import sys


def setup_logging(level: int = logging.INFO) -> None:
    """force=True: uvicorn/라이브러리가 먼저 잡은 핸들러를 덮어쓴다."""
    logging.basicConfig(
        level=level,
        format="%(asctime)s | %(levelname)-7s | %(name)s | %(message)s",
        stream=sys.stdout,
        force=True,
    )


def get_logger(name: str) -> logging.Logger:
    return logging.getLogger(name)
