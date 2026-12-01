"""한국어 + 복합 모델코드 토크나이저.
16ZD90SP-KR0193 -> 16zd90sp-kr0193(전체), 16zd90sp(베이스), kr0193(일련번호), kr, 0193 등."""
import re

_CODE_RE = re.compile(r"[A-Za-z0-9]+(?:-[A-Za-z0-9]+)+")
_WORD_RE = re.compile(r"[A-Za-z0-9]+|[가-힣]+")


def tokenize(text: str) -> list[str]:
    tokens: list[str] = []
    lowered = text.lower()
    for code in _CODE_RE.findall(lowered):
        tokens.append(code)
        parts = code.split("-")
        tokens.extend(parts)
        for p in parts:
            m = re.match(r"([a-z]+)(\d+)$", p)
            if m:
                tokens.extend([m.group(1), m.group(2)])
    for w in _WORD_RE.findall(lowered):
        tokens.append(w)
        if re.fullmatch(r"[가-힣]+", w) and len(w) > 1:
            tokens.extend(w[i:i + 2] for i in range(len(w) - 1))  # 2-gram
    return tokens
