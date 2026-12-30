# T1~T8 시험 계획 (실행 전에 확정한 예상 결과)

자동 시험: `uv run --offline python -m unittest tests.test_scenarios`
자동 시험은 가짜 도구를 쓴다. 실제 서비스 증빙: T1, T2, T4, T5, T7. **T3, T6, T8은 가짜 도구 시험만 있다.** (예상 결과 열은 시험 전 그대로다.)

## 판정 규칙

- 승인 전에는 외부 쓰기를 하지 않는다. 순서는 Sheets → Notion → Slack.
- 게시할 항목이 0건이면(모든 피드 실패 포함) 승인 요청 없이 FAILED.
- 잘못된 요청 본문은 422로 거절하고 감사로그에 `input` 항목을 남긴다(입력 값은 남기지 않는다).
- 확정 실패(ToolError): 완료한 단계를 역순으로 보상하고 다시 조회해 확인한다. 완료한 단계가 없으면 FAILED.
- retryable ToolError: 매번 find_existing을 먼저 하고 최대 2번 더 시도한다.
- 결과 불명(timeout 등): 조회만 최대 3번. 온전한 객체를 찾으면 계속, 못 찾으면 **다시 보내지 않고** MANUAL_REQUIRED.
  지금 없어도 늦게 반영될 수 있기 때문이다. 이때 앞 단계는 자동 보상하지 않고 남은 객체로 기록한다.
- 조회로 찾은 객체가 verify에 실패하면 보상 후 다시 쓴다(같은 재시도 한도). 이 경로는 **가짜 도구 시험에서만** 확인했다.
- 실제 Notion 어댑터는 반쪽 페이지를 돌려주지 않고 조회 오류를 낸다. 이어 쓰기 실패 후 휴지통 이동까지 실패하면
  다시 쓰지 않고 MANUAL_REQUIRED로 끝나며 사람이 페이지를 확인한다.

## 시나리오

| ID | 입력 / 주입 | 예상 상태 | 예상 외부 변경 | 보상 | 실제 서비스 증빙 | 실패 주입(FAULT) |
| --- | --- | --- | --- | --- | --- | --- |
| T1 | 예약 실행 → 승인 | WAITING_APPROVAL → SUCCEEDED | 원장 1행, Notion 1쪽, Slack 1건 | 없음 | 통과 (예약, `run-30f509aa011042f8`) | 없음 |
| T2 | 실행 → 거절 | REJECTED | 없음 | 없음 | 통과 (`run-528e382b9ab8448d`) | 없음 |
| T3 | 허용 값 밖의 LLM 출력(수집은 실제, 검증 실패 시 2번 재시도 후 종료) | FAILED | 없음 | 없음 | 주입 허용 | `bad_llm` |
| T4 | 같은 날짜(같은 event_key) 재실행 | 기존 run_id 반환 | 추가 생성 없음 | 없음 | 통과 | 없음 |
| T5-a | 같은 승인 재전송 / 반대 결정 | 200 duplicate / 409 | 추가 생성 없음 | 없음 | 통과 (`run-30f509aa011042f8`) | 없음 |
| T5-b | 토큰 없음·틀린 토큰 | 401, WAITING_APPROVAL 유지 | 없음 | 없음 | 통과 (`run-528e382b9ab8448d`) | 없음 |
| T6-a | Notion timeout(요청 미반영) | MANUAL_REQUIRED | 원장 1행만 남음, Slack 없음 | 자동 보상 안 함 | 주입 허용 | `notion_timeout` |
| T6-b | Notion 쓰기 성공 후 응답 유실 | SUCCEEDED | 각 1건(중복 없음) | 없음 | 주입 허용 | `notion_timeout_after_write` |
| T6-c | Notion 일시 오류 반복 | COMPENSATED (Notion 3회 시도) | 원장 행 CANCELLED | Sheets | 주입 허용 | `notion_retryable` |
| T7 | Slack 확정 실패 | COMPENSATED | Notion 휴지통, 원장 행 CANCELLED | Notion → Sheets, 재조회 | 통과 (`run-a9f9e585788f42d3`) | `slack_fail` |
| T8 | Slack 실패 + Sheets 보상 실패 | MANUAL_REQUIRED | 원장 행 RECORDED 잔존, Notion 휴지통 | Notion 성공, Sheets 실패 | 주입 허용 | `slack_fail,sheets_compensate_fail` |

## 실제 시연 방법

1. `.env`를 채우고 `uv run --offline uvicorn briefing.app:app --app-dir src --host 127.0.0.1 --port 8000 --loop asyncio:SelectorEventLoop`
2. 주입 시험은 서버를 켜기 전에 `FAULT` 환경변수를 지정하고, 끝나면 지운다.
   PowerShell: `$env:FAULT="slack_fail"` / `Remove-Item Env:FAULT`
3. `http://127.0.0.1:8000/review`에서 실행·승인한다. 하루에 여러 번 시험하려면 slot을 붙인다:
   `POST /v1/runs` 본문 `{"slot":"t7"}` (헤더 `X-Approver-Token`)
4. 증빙: `logs/audit.jsonl`의 해당 run_id, 각 서비스의 실행 전후 화면.

## 알려진 한계

- 서버 프로세스 1개를 전제로 한다. Exactly-once는 보장하지 않는다.
- `DATABASE_URL`이 없으면 서버를 끌 때 승인 대기가 사라진다(해당 실행은 FAILED로 표시).
- 서버가 꺼져 있었거나 PC 절전으로 10분 넘게 지난 예약 회차는 실행하지 않고 감사로그에 `missed`를 남긴다.
- 예약 실행과 slot 없는 수동 실행은 같은 날짜 키를 쓴다. 예약 실행을 증빙할 날에는 수동 시험에 slot을 붙인다.
- 서버를 2개 켜지 않는다. 같은 DB를 쓰면 같은 쓰기를 두 번 보내지는 않지만 해당 실행이 MANUAL_REQUIRED가 될 수 있다.
- 감사로그는 실습용이며 위변조를 막지 않는다.
