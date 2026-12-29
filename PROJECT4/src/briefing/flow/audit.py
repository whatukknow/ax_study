"""추가 전용 감사로그(JSONL)와 비밀값 마스킹. 위변조 방지 장치는 아니다."""
import json
import os
import re
from datetime import datetime, timedelta, timezone
from pathlib import Path

# Windows에는 tzdata가 없을 수 있어 고정 UTC+9를 쓴다(한국은 서머타임이 없다).
KST = timezone(timedelta(hours=9), "KST")

SECRET_ENV = ("OPENAI_API_KEY", "APPROVER_TOKEN", "NOTION_TOKEN", "SLACK_BOT_TOKEN", "DATABASE_URL")
SECRET_PATTERNS = [
    r"sk-[A-Za-z0-9_\-]{8,}",
    r"xox[a-z]-[A-Za-z0-9\-]{8,}",
    r"(?:ntn_|secret_)[A-Za-z0-9]{8,}",
    r"ya29\.[A-Za-z0-9_\-.]+",
    r"(?i)bearer\s+[A-Za-z0-9_\-.=]+",
    r"(?<=://)[^/\s:@]+:[^/\s@]+(?=@)",
    r"-----BEGIN [A-Z ]*PRIVATE KEY-----[\s\S]*?(?:-----END [A-Z ]*PRIVATE KEY-----|$)",
]


def mask(text: str) -> str:
    for name in SECRET_ENV:
        value = os.getenv(name, "").strip()
        if len(value) >= 4:
            text = text.replace(value, "***")
    for pattern in SECRET_PATTERNS:
        text = re.sub(pattern, "***", text)
    return text


def mask_target(target: str | None) -> str | None:
    """쓰기 대상의 긴 식별자(시트·페이지·채널 ID)는 앞 4자리만 남긴다."""
    if target is None:
        return None
    return re.sub(r"[A-Za-z0-9_\-]{8,}", lambda found: found[0][:4] + "***", target)


def _mask_value(value):
    if isinstance(value, str):
        return mask(value)
    if isinstance(value, list):
        return [_mask_value(item) for item in value]
    if isinstance(value, dict):
        return {key: _mask_value(item) for key, item in value.items()}
    return value


def describe(error: BaseException) -> str:
    """예외를 마스킹한 짧은 문자열로 바꾼다."""
    return mask(f"{type(error).__name__}: {error}")[:300]


class AuditLog:
    def __init__(self, path: Path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)

    def write(self, node: str, *, run_id: str = "", event_key: str = "", **fields) -> None:
        record = {"ts": datetime.now(KST).isoformat(timespec="milliseconds"),
                  "run_id": run_id, "event_key": event_key, "node": node}
        for key, value in fields.items():
            if value is not None:
                record[key] = _mask_value(value)
        with self.path.open("a", encoding="utf-8") as file:
            file.write(json.dumps(record, ensure_ascii=False) + "\n")
