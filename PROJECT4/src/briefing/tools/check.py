"""세 도구의 접근 권한을 읽기 전용으로 점검한다. 비밀값은 출력하지 않는다.

실행: uv run --offline python -m briefing.tools.check
"""
import asyncio
import sys

from briefing.ports import ToolError
from briefing.tools.factory import build_steps


async def check(steps) -> bool:
    all_ok = True
    for step in steps:
        try:
            await step.check_access()
        except ToolError as error:
            print(f"{step.name}: 실패 - {error}")
            all_ok = False
        except Exception as error:  # 내용은 숨기고 종류만 알린다.
            print(f"{step.name}: 실패 - 예상하지 못한 오류 ({type(error).__name__})")
            all_ok = False
        else:
            print(f"{step.name}: OK")
    return all_ok


if __name__ == "__main__":
    sys.exit(0 if asyncio.run(check(build_steps())) else 1)
