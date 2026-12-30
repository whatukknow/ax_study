"""승인 화면. review/ 의 HTML·CSS·JS를 한 문서로 합쳐 내려준다(외부 파일을 받지 않는다).

기사 내용은 textContent로만 넣어 HTML로 해석되지 않는다. 토큰은 헤더로만 보낸다.
"""
from pathlib import Path

_DIR = Path(__file__).with_name("review")


def _read(name: str) -> str:
    return (_DIR / name).read_text(encoding="utf-8")


PAGE = _read("index.html").replace("/*__CSS__*/", _read("style.css")).replace("/*__JS__*/", _read("app.js"))
