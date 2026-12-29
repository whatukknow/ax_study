import socket
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

# 일부 Windows PC에서는 표준 socket.socketpair()가 가끔 WinError 10014로 실패한다(프로젝트 코드와 무관).
# 시험마다 asyncio 이벤트 루프를 새로 만들며 이 함수를 부르므로, 시험에서만 이 오류를 다시 시도한다.
_socketpair = socket.socketpair


def _retry_socketpair(*args, **kwargs):
    for _ in range(20):
        try:
            return _socketpair(*args, **kwargs)
        except OSError as error:
            if getattr(error, "winerror", None) != 10014:
                raise
    return _socketpair(*args, **kwargs)


socket.socketpair = _retry_socketpair
