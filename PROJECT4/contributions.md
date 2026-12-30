# 기여 기록

## 1. 팀 구성

**1인 팀**입니다. 팀원 간 분업, PR 리뷰, 다른 팀원의 재현은 없습니다.

## 2. 누가 무엇을 했나

| 일 | 수행 |
|---|---|
| 작업 지시와 방향 | 사용자 |
| 코드와 시험 작성 | 사용자의 지시에 따라 Claude Code 에이전트 |
| 코드 검토 | Claude Code 에이전트 |
| 문서 작성 | Claude Code 에이전트 |
| 직접 작성·수정한 코드 | 사용자: Slack 제목 수 3→5, 시험 1개 추가 (4절) |

- 에이전트의 검토는 **팀원 리뷰가 아닙니다.** 에이전트의 시험 실행도 팀원 재현이 아닙니다.
- 승인 버튼을 누르는 것은 구현 기여가 아닙니다.

### 영역별 역할

| 영역 | 파일 | 작성 |
|---|---|---|
| 수집·분류 | `src/briefing/collect/`, `tests/test_collect.py` | 에이전트 |
| 도구 어댑터 | `src/briefing/tools/`, `tests/test_tools.py` | 에이전트 |
| 그래프·승인·복구 | `src/briefing/flow/`, `app.py`, `tests/test_flow.py`, `tests/test_scenarios.py` | 에이전트 |

## 3. 사용자가 내린 결정

본인이 기억하는 결정과 이유를 직접 적습니다.

| 날짜 | 결정 | 이유 |
|---|---|---|
|  |  |  |

## 4. 내가 직접 작성·수정한 코드 (본인이 채우는 구역)

> 실제로 직접 고친 뒤에만 적습니다. 에이전트가 고친 것은 여기에 적지 않습니다.

| 날짜 | 파일·함수 | 바꾼 내용 | 확인한 방법 (정상 / 실패) | 커밋 |
|---|---|---|---|---|
| 2026-12-30 | `tools/slack.py`의 `build_text`, `tests/test_tools.py`의 `SlackTest.test_top_five_headlines` | Slack 메시지의 기사 제목을 3개에서 5개로. 에이전트가 수정 위치와 시험 코드를 제안했고, 사용자가 메모장에서 직접 붙여 넣고 고쳐 저장 | 수정 전: 새 시험 실패(`3 != 5`) / 수정 후: 76개 통과 ([출력](docs/evidence/unit_tests_20261230.txt)) | 업로드 커밋 |

### 직접 해 볼 만한 작은 수정 (제안일 뿐, 아직 한 것이 아님)

**제안 1. Slack 메시지의 제목 수 바꾸기** (쉬움, 2026-12-30에 완료)

- 위치: `src/briefing/tools/slack.py`의 `build_text`, `briefing.items[:3]`
- 3을 5로 바꾸고, `tests/test_tools.py`의 `SlackTest`에 "제목이 5개까지만 들어간다"는 시험을 1개 추가합니다.

**제안 2. 분류별 최대 건수 바꾸기** (보통)

- 위치: `src/briefing/collect/pipeline.py`의 `MAX_PER_CATEGORY = 8`
- 예를 들어 5로 바꾸면 `tests/test_collect.py`의 `test_llm_exclusion_and_category_cap`에서
  제외 건수 `"분류별 한도 초과": 2`가 맞지 않게 됩니다. 왜 그런지 계산해 시험을 직접 고칩니다.

시험 명령:

```powershell
uv run --offline python -m unittest discover -s tests -t .
```

## 5. 내가 설명할 수 있어야 하는 것 (발표 전 점검)

- [ ] 승인 전에 외부 쓰기가 없는 이유 (`graph.py`의 노드 순서와 `interrupt`)
- [ ] 같은 이벤트·같은 승인을 다시 보내면 어떻게 되는지 (`store.py`, `service.py`)
- [ ] `ToolError`와 `OutcomeUnknown`의 차이
- [ ] 결과 불명일 때 다시 보내지 않고, 앞 단계를 자동 보상하지 않는 이유
- [ ] Slack을 마지막에 두는 이유
- [ ] 무엇이 가짜 시험이고 무엇이 아직 실제로 확인되지 않았는지

## 6. 타인 검토·재현

| 누가 | 날짜 | 무엇을 | 결과 |
|---|---|---|---|
|  |  |  |  |
