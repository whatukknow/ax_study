# 모듈 계약 (작성 에이전트 공용)

업무: 매일 금융 기사 수집 → 거르기 → LLM 분류·요약 → 사람 승인 → Google Sheets 원장 → Notion 보고서 → Slack 게시 → 확인.
실패 시 이미 만든 것을 역순으로 보상. 가이드라인 상태: RECEIVED→VALIDATED→PLANNED→WAITING_APPROVAL→EXECUTING→SUCCEEDED,
분기 REJECTED/FAILED/COMPENSATING/COMPENSATED/MANUAL_REQUIRED.

공용(수정 금지): src/briefing/{models.py,ports.py,config.py}

| 담당 | 폴더 | 공개 진입점 |
|---|---|---|
| A 수집 | src/briefing/collect/, tests/test_collect.py | `async collect.pipeline.build_briefing(date: str, *, llm, watch_keywords: list[str], fetcher=None) -> Briefing` , `collect.pipeline.make_llm()` |
| B 도구 | src/briefing/tools/, tests/test_tools.py | `tools.factory.build_steps() -> list[ExternalStep]` (순서: sheets, notion, slack) |
| C 흐름 | src/briefing/flow/, src/briefing/app.py, tests/test_flow.py, tests/test_scenarios.py | `uvicorn briefing.app:app --app-dir src` |

규칙: 테스트는 `uv run --offline python -m unittest discover -s tests -t .` (표준 unittest, 새 패키지 설치 금지, `uv add` 금지, uv는 항상 --offline).
실행 import는 `sys.path`에 src가 필요하므로 tests/__init__.py에서 추가한다(이미 있음).
.env 파일은 읽거나 출력하지 않는다. 비밀값은 로그·예외 메시지·감사로그에 남기지 않는다. git 명령으로 커밋·push하지 않는다.
