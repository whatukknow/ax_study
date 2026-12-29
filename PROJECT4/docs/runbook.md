# 운영·복구 안내 (runbook)

모든 명령은 PowerShell에서 프로젝트 폴더(예: `$HOME\ax_study\PROJECT4`)에서 실행합니다.

## 1. 시작

```powershell
docker compose up -d db
$env:PYTHONPATH="src"; uv run --offline python -m briefing.tools.check; Remove-Item Env:PYTHONPATH
uv run --offline uvicorn briefing.app:app --app-dir src --host 127.0.0.1 --port 8000 --loop asyncio:SelectorEventLoop
```

- 서버는 1개만 켭니다.
- 예약 실행을 쓰려면 그 시각에 PC가 켜져 있고 절전이 아니어야 합니다.
- 승인 화면: <http://127.0.0.1:8000/review>

## 2. 중단

1. 가능하면 상태가 `EXECUTING`·`COMPENSATING`인 실행이 없을 때 끕니다.
2. 서버 창에서 `Ctrl+C`.
3. `docker compose stop db`

`data\briefing.db`(중복 방지 기록)와 Docker 볼륨은 지우지 않습니다. 지우면 중복 게시를 막지 못할 수 있습니다.

### 급히 멈춰야 할 때

게시하면 안 되는 내용을 발견하면:

- 승인 전: **거절**을 누릅니다. 외부 변경이 없습니다.
- 승인 후: 먼저 실행이 끝나 상태를 확인한 뒤 6절 절차로 직접 정리합니다.
  `DATABASE_URL`(PostgreSQL)을 쓰면, 실행 중에 서버를 꺼도 다시 켤 때 이어서 실행합니다.
  메모리 저장이면 이어지지 않고 `FAILED` 또는 `MANUAL_REQUIRED`로 보입니다.

## 3. 실행 상태 확인

승인 화면에 `run_id`를 넣고 **조회**를 누릅니다. 감사로그로 보려면:

```powershell
Get-Content logs\audit.jsonl -Encoding utf8 | Select-String "run-여기에ID"
```

`run_id`를 모르면 최근 기록을 봅니다.

```powershell
Get-Content logs\audit.jsonl -Encoding utf8 -Tail 30
```

## 4. 상태별 조치

| 상태 | 뜻 | 할 일 |
|---|---|---|
| `WAITING_APPROVAL` | 승인 대기 | 내용 확인 후 승인 또는 거절 |
| `EXECUTING` / `COMPENSATING` | 처리 중 | 잠시 후 조회. 새 요청을 반복해서 보내지 않기 |
| `SUCCEEDED` | 완료 | 없음 |
| `REJECTED` | 거절 종료 | 다시 하려면 새 `slot` |
| `FAILED` | 외부 변경 전에 종료 | `errors`에서 원인 확인 후 새 `slot` |
| `COMPENSATED` | 되돌림 완료 | 세 서비스를 눈으로 한 번 확인, 원인 해결 후 새 `slot` |
| `MANUAL_REQUIRED` | 사람이 정리해야 함 | 6절 |

끝난 실행은 다시 실행되지 않습니다. 같은 날짜에 다시 만들려면 `slot`이 필요합니다(README 4-4).
새 `slot`은 **새 게시물**을 만들므로, 먼저 이전 실행이 남긴 것이 없는지 확인합니다.

## 5. 재시도 규칙

- 자동 재시도: 읽기는 제한 횟수까지, 쓰기는 "변경 없음이 확실한" 오류에만 최대 2번 더.
- 쓰기 결과 불명: 자동 재전송 **없음**. 조회만 합니다.
- 사람도 결과를 확인하기 전에는 다시 보내지 않습니다.
- 같은 승인을 다시 보내는 것은 안전합니다(한 번만 적용). 저장만 되고 재개되지 못한 승인은 이어서 처리합니다.

## 6. MANUAL_REQUIRED 수동 복구

### 중요

쓰기 결과를 알 수 없어 `MANUAL_REQUIRED`가 되면, **앞 단계에서 성공한 것도 자동으로 되돌리지 않습니다.**
예를 들어 Notion에서 멈추면 Sheets 원장 행은 `RECORDED`인 채로 남습니다.

### 절차

1. 승인 화면에서 조회해 `manual`의 `reason`, `leftovers`(남은 객체), `instructions`를 확인합니다.
   `id`가 빈 항목은 만들어졌는지 모르는 것입니다.
2. 감사로그에서 마지막 `error`를 확인합니다.
3. **세 서비스를 모두** 직접 확인합니다(아래 표).
4. 유지할지 취소할지 정합니다. 취소는 Slack → Notion → Sheets 순서로 합니다.
5. 늦게 반영될 수 있으므로 몇 분 뒤 다시 확인합니다.
6. 아래 기록표를 채웁니다.

| 서비스 | 찾는 방법 | 취소 방법 |
|---|---|---|
| Slack | 테스트 채널에서 마지막 줄 `run: <run_id>` | 메시지 삭제. 이미 읽혔으면 정정 안내 |
| Notion | 상위 페이지 아래 제목 끝 `[<run_id>]` | 페이지를 휴지통으로 이동 |
| Sheets | 원장 A열의 `run_id` | C열(status)을 `CANCELLED`로 변경 (행은 남기기) |

앱의 상태는 `MANUAL_REQUIRED`로 남습니다. 앱 안에 "처리 완료"로 바꾸는 기능은 없으므로 기록표에 남깁니다.

### 수동 복구 기록표

| run_id | 확인 시각 | 남아 있던 것 | 조치 | 담당자 | 재확인 결과 |
|---|---|---|---|---|---|
|  |  |  |  |  |  |

## 7. 실패 시연 (FAULT)

**서버를 켜기 전에** 지정하고, 끝나면 서버를 끄고 지웁니다. 새 `slot`으로 실행합니다.

```powershell
$env:FAULT="slack_fail"
uv run --offline uvicorn briefing.app:app --app-dir src --host 127.0.0.1 --port 8000 --loop asyncio:SelectorEventLoop
# 시험 후 Ctrl+C
Remove-Item Env:FAULT
```

| 값 | 예상 결과 | 주의 |
|---|---|---|
| `slack_fail` | `COMPENSATED` | Sheets·Notion은 실제로 쓰고 되돌림 |
| `slack_fail,sheets_compensate_fail` | `MANUAL_REQUIRED` | 원장 행이 남으므로 6절로 정리 |
| `notion_timeout` | `MANUAL_REQUIRED` | 원장 행이 남으므로 6절로 정리 |
| `notion_timeout_after_write` | `SUCCEEDED` (중복 없음) | 실제 게시됨 |
| `notion_retryable` | `COMPENSATED` | Notion 3번 시도 |
| `bad_llm` | `FAILED` | 외부 쓰기 없음 |

`<도구>_fail`, `_retryable`, `_timeout`, `_timeout_after_write`, `_compensate_fail`을 세 도구에 쓸 수 있습니다.
모르는 값을 넣으면 서버가 시작되지 않습니다. 감사로그의 `startup` 줄에 주입 사실이 남습니다.

## 8. 자주 만나는 문제

| 증상 | 확인할 것 |
|---|---|
| 서버가 시작하다 DB 연결 오류 | Docker Desktop과 `docker compose ps`. 포트 5434. `--loop asyncio:SelectorEventLoop` 옵션 |
| `WinError 10014` | 개발 PC에서 무작위로 발생(Python 표준 `socket.socketpair()`에서도 재현, 정확한 원인 미확인). **먼저 실행 상태와 세 서비스를 확인**하고, 서버 시작 중이었다면 다시 실행 |
| 503 | `.env`의 `APPROVER_TOKEN`이 비어 있음 |
| 401 | 입력한 토큰이 다름 |
| 409 | 이미 처리했거나 승인 대기 상태가 아님 |
| 422 | `slot` 형식 또는 본문에 허용하지 않는 항목 |
| `수집/LLM 실패` | LLM 키, 모델 이름, 네트워크 |
| `게시할 기사가 0건` | 피드 수집 실패 수(`source_errors`) 확인 |
| 예약 실행이 안 됨 | `SCHEDULE_TIME`, 서버가 켜져 있었는지, 감사로그의 `missed`. 같은 날짜 수동 실행(slot 없음)이 있었는지 |
| 도구 점검 실패 | [setup_accounts.md](setup_accounts.md)의 메시지 표 |

## 9. 로그·데이터 보관

- `logs/`와 `data/`는 `.gitignore`에 있어 git에 올라가지 않습니다.
  제출용 감사 자료는 비밀값이 없는지 확인한 뒤 **직접 따로 복사**해야 합니다.
- 테스트 서비스의 원장·보고서·메시지는 평가와 재현이 끝날 때까지 유지합니다.
- 정리할 때는 6절의 취소 방법을 씁니다. 다시 만들려면 새 `slot`으로 실행합니다.
