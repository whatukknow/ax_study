# 구조

## 1. 구성 요소

| 구성 | 파일 | 역할 |
|---|---|---|
| API·승인 화면 | `src/briefing/app.py`, `flow/review_page.py`, `flow/review/` | 실행 시작, 조회, 승인·거절, 승인자 확인 |
| 실행 관리 | `flow/service.py` | 중복 처리, 승인 재개, 재시작 복구, 예약 실행 |
| 그래프 | `flow/graph.py` | 노드, 분기, 재시도, 보상 |
| 저장소 | `flow/store.py` | SQLite `data/briefing.db` (실행, 승인, 쓰기 표시) |
| 체크포인터 | `app.py` | PostgreSQL(`DATABASE_URL`) 또는 메모리 |
| 감사로그 | `flow/audit.py` | `logs/audit.jsonl`에 한 줄씩 추가 |
| 수집 | `collect/` | RSS, 거르기, LLM 분류 |
| 도구 | `tools/` | Sheets, Notion, Slack REST API |

## 2. 시작 트리거

- **스케줄(기본)**: 서버 안의 작업이 매일 `SCHEDULE_TIME`(한국 시간, UTC+9)에 실행합니다.
  예정 시각보다 10분 넘게 늦게 깨어나면 실행하지 않고 감사로그에 `missed`를 남깁니다.
- **수동**: `POST /v1/runs` (승인 화면의 버튼).

중복 회차 키(`event_key`)는 `briefing:YYYY-MM-DD`이며, 수동 실행에 `slot`을 주면 `briefing:YYYY-MM-DD:slot`입니다.
같은 키가 다시 오면 새로 만들지 않고 기존 실행을 돌려줍니다. 내부 실행 ID `run_id`는 `run-`과 16자리 문자열입니다.

## 3. 그래프

```mermaid
flowchart TD
  START([START]) --> collect[collect<br/>RSS 수집 + LLM 분류]
  collect -->|성공| validate
  collect -->|실패: FAILED| END1([END])
  validate -->|VALIDATED| plan
  validate -->|0건 등: FAILED| END1
  plan --> gate
  gate --> approval[approval<br/>interrupt 로 멈춤]
  approval -->|APPROVE| sheets
  approval -->|REJECT| END1
  sheets -->|성공| notion
  notion -->|성공| slack
  slack -->|성공| verify
  verify -->|모두 확인: SUCCEEDED| END1
  verify -->|객체 이상: COMPENSATING| compensate
  sheets -->|FAILED 또는 MANUAL_REQUIRED| END1
  notion -->|확정 실패: COMPENSATING| compensate
  slack -->|확정 실패: COMPENSATING| compensate
  notion -->|MANUAL_REQUIRED| END1
  slack -->|MANUAL_REQUIRED| END1
  verify -->|조회 불가: MANUAL_REQUIRED| END1
  compensate -->|COMPENSATED 또는 MANUAL_REQUIRED| END1
```

## 4. 상태 전이

```mermaid
stateDiagram-v2
  [*] --> RECEIVED
  RECEIVED --> VALIDATED: 형식·건수·날짜·출처 확인
  RECEIVED --> FAILED: 수집·LLM·검증 실패
  VALIDATED --> PLANNED: 작업안 작성
  PLANNED --> WAITING_APPROVAL: 승인 대기
  WAITING_APPROVAL --> EXECUTING: 승인
  WAITING_APPROVAL --> REJECTED: 거절
  EXECUTING --> SUCCEEDED: 세 곳 재조회 확인
  EXECUTING --> FAILED: 첫 단계 확정 실패
  EXECUTING --> COMPENSATING: 뒤 단계 확정 실패 또는 확인 실패
  EXECUTING --> MANUAL_REQUIRED: 결과 불명, 조회 불가
  COMPENSATING --> COMPENSATED: 역순 보상 확인
  COMPENSATING --> MANUAL_REQUIRED: 보상 실패
```

끝난 상태는 `SUCCEEDED`, `REJECTED`, `FAILED`, `COMPENSATED`, `MANUAL_REQUIRED`입니다.

예외: 메모리 체크포인터에서 서버를 다시 켜면 체크포인트가 사라집니다. 이때 조회하면
`EXECUTING`·`COMPENSATING`이던 실행은 `MANUAL_REQUIRED`, 그 밖의 끝나지 않은 실행은 `FAILED`로 보여 줍니다.

## 5. 상태 스키마 (`flow/graph.py`의 `State`)

| 필드 | 형식 | 내용 |
|---|---|---|
| `run_id` | str | 내부 실행 ID, 체크포인트의 `thread_id` |
| `event_key` | str | 중복 회차 키 |
| `date` | str | 브리핑 날짜(KST) |
| `status` | str | 위의 상태 |
| `briefing` | dict 또는 None | 검증된 브리핑(LLM 구조화 출력의 결과) |
| `plan` | list[dict] | 순서, 도구, 대상, 작업 |
| `risks` | list[str] | 승인 화면의 위험 안내 |
| `approval` | dict 또는 None | `action`, `approver_id`, `comment` |
| `completed` | list[str] | 완료한 단계 이름 |
| `refs` | dict | 단계별 외부 객체 `id`, `url` |
| `errors` | list[str] | 오류 사유 |
| `retries` | dict[str, int] | 단계별 추가 시도 번호 |
| `compensation` | list[dict] | 도구, 객체 ID, 성공 여부, 오류 |
| `manual` | dict 또는 None | 사유, 담당자, 남은 객체, 복구 절차 |

### 브리핑 형식 (`models.py`)

`Briefing`: `date`, `items`, `collected`, `dropped`(제외 사유별 건수), `source_errors`

`BriefItem`: `category`(`MACRO`/`LISTED`/`UNLISTED`), `sector`, `headline`, `summary`, `market_note`,
`evidence`(`OFFICIAL`/`MULTI`/`SINGLE`), `sources`(URL), `article_ids`, `watch_hits`

## 6. 수집과 LLM 단계

1. RSS 8개 피드(한국은행 2, 미국 연준, 유럽중앙은행, 한국경제 4)를 동시에 읽습니다. 피드 1개가 실패해도 계속합니다.
2. 규칙으로 거릅니다: 최근 36시간 밖, 제목 없음, 중복 URL, 광고 표현, 거의 같은 제목.
3. 최대 60건을 30건씩 LLM에 보냅니다(최대 2묶음).
4. LLM 출력은 Pydantic `Groups` 형식으로 받고, 모르는 ID·반복 ID·빈 제목이면 거부합니다.
   묶음당 최대 3번(처음 + 2번) 시도 후 실패하면 `FAILED`입니다.
5. 링크와 출처는 LLM이 아니라 수집한 기사에서 가져옵니다. 근거 등급도 코드가 정합니다.
6. 분류마다 최대 8건을 남깁니다.

## 7. 승인 경계

```mermaid
flowchart LR
  subgraph 승인전[승인 전: 읽기와 준비만]
    A[collect] --> B[validate] --> C[plan] --> D[gate]
  end
  D --> E[approval: interrupt]
  subgraph 승인후[승인 후: 외부 쓰기]
    F[sheets] --> G[notion] --> H[slack] --> I[verify]
  end
  E -->|APPROVE| F
```

- 중단: `interrupt()`로 멈추고 체크포인터에 저장합니다.
- 재개: 같은 `thread_id`(=`run_id`)에 `Command(resume=...)`를 보냅니다.
- 인증: `X-Approver-Token` 헤더를 `APPROVER_TOKEN`과 비교합니다. 틀리면 401, 설정이 없으면 503.
  승인자 ID는 서버 설정(`APPROVER_ID`)에서 정하며, 본문에 `approver_id`를 넣으면 422입니다.
- 중복 방지: 실행별 잠금, `approvals` 표의 첫 결정만 저장, 반대 결정 409, 대기 상태가 아니면 409.
- 복구: 서버를 켤 때 중간에 멈춘 실행을 이어갑니다(영속 체크포인터에서만).

| API | 인증 | 설명 |
|---|---|---|
| `POST /v1/runs` | 토큰 | 실행 시작 또는 기존 실행 반환. 본문 `{"slot": "..."}`(선택) |
| `GET /v1/runs/{run_id}` | 토큰 | 상태 조회 |
| `POST /v1/runs/{run_id}/approval` | 토큰 | 본문 `{"action": "APPROVE" 또는 "REJECT", "comment": "..."}` |
| `GET /v1/runs` | 토큰 | 최근 실행 30개 목록(읽기 전용) |
| `GET /review` | 없음(화면만) | 승인 화면. 데이터 요청에는 토큰이 필요 |

## 8. 공통 호출 규칙

### 오류 두 종류 (`ports.py`)

- `ToolError`: 외부에 변경이 없는 것이 **확실한** 실패. `retryable`이면 다시 시도할 수 있습니다.
- `OutcomeUnknown`: 쓰기 결과를 **모름**. 조회 없이 다시 보내면 안 됩니다.

### HTTP (`tools/base.py`)

| 상황 | 읽기 | 쓰기 |
|---|---|---|
| 연결 실패(연결 timeout 포함) | 재시도 가능 `ToolError` | 재시도 가능 `ToolError` |
| 그 밖의 통신 오류(응답 timeout 등) | 재시도 가능 `ToolError` | `OutcomeUnknown` |
| 5xx, 408 | 재시도 가능 `ToolError` | `OutcomeUnknown` |
| 429 | 재시도 가능 `ToolError` | 재시도 가능 `ToolError` |
| 그 밖의 4xx | 재시도 불가 `ToolError` | 재시도 불가 `ToolError` |

### 제한값

| 항목 | 값 |
|---|---|
| HTTP timeout | 20초(연결 5초) |
| 외부 호출 1건 전체(`CALL_TIMEOUT`) | 120초 |
| 어댑터 안의 HTTP 읽기 | 최대 3번 |
| 어댑터 안의 HTTP 쓰기 | 1번 |
| 그래프의 읽기 작업(`find_existing`, `verify`, `is_compensated`) | 최대 3번 (어댑터의 3번과 겹쳐질 수 있음) |
| 그래프의 다시 쓰기 | 재시도 가능 `ToolError`일 때 최대 2번 추가 |
| 결과 불명 후 확인 조회 | 최대 3번, 사이에 0·1·2초 대기 |

### 쓰기 순서 (`_execute`)

1. 항상 `find_existing`(이미 만들었는지 조회)을 먼저 합니다.
2. 쓰기 직전에 SQLite에 `intent`(쓰기를 보냈을 수 있음) 표시를 남깁니다.
3. 표시가 있는데 조회에 없으면 다시 보내지 않고 `MANUAL_REQUIRED`입니다.
4. 결과 불명이면 조회만 합니다. 못 찾으면 `MANUAL_REQUIRED`입니다.
5. 조회로 찾은 객체는 `verify`를 통과해야 완료입니다.

## 9. 도구 계약

공통 메서드: `find_existing`, `execute`, `verify`, `compensate`, `is_compensated` (접근 점검용 `check_access`).
실행 순서는 Sheets → Notion → Slack입니다. 아래 내용은 코드 기준입니다. **실제 서비스에서는 T1, T2, T4, T5, T7 경로를 확인했고**, T3·T6·T8 경로는 가짜 도구로만 확인했습니다.

### 9-1. Google Sheets (원장)

| 항목 | 내용 |
|---|---|
| 인증 | 서비스 계정 JSON 키로 JWT 서명 → access token |
| 권한 범위 | `https://www.googleapis.com/auth/spreadsheets`. 시트를 서비스 계정에 편집자로 공유해야 함 |
| 입력 | `run_id`, `date`, `RECORDED`, 항목 수, 시각 |
| 출력 | `id` = `run_id`, `url` = 시트 주소 |
| 변경 전 상태 | 해당 `run_id` 행 없음 |
| 쓰기 | `A:E`에 행 추가(`valueInputOption=RAW`, 수식 해석 안 함) |
| 성공 확인 | `A:E`를 읽어 `CANCELLED`가 아닌 `run_id` 행이 있는지 |
| timeout·재시도 | 8절 공통 규칙 |
| 보상 | 행을 지우지 않고 C열을 `CANCELLED`, E열을 시각으로 변경 |
| 보상 확인 | `CANCELLED`가 아닌 행이 없는지 |

### 9-2. Notion (보고서)

| 항목 | 내용 |
|---|---|
| 인증 | 통합(connection) 토큰 `NOTION_TOKEN`, `Notion-Version: 2026-12-01` |
| 권한 범위 | 읽기·업데이트·삽입. 상위 페이지에 연결을 추가해야 함 |
| 입력 | 브리핑, 상위 페이지 ID |
| 출력 | 페이지 `id`, `url`. 제목은 `금융 뉴스 브리핑 날짜 [run_id]` |
| 변경 전 상태 | 해당 `[run_id]` 페이지 없음 |
| 쓰기 | 페이지 생성 1번, 블록이 100개나 크기 한도를 넘으면 이어 쓰기 |
| 성공 확인 | 휴지통이 아니고 마지막 블록 `- 보고서 끝 -`이 있는지 |
| timeout·재시도 | 8절 공통 규칙. 여러 번 나눠 써도 `execute` 전체가 120초 제한 |
| 보상 | 휴지통으로 이동(`in_trash: true`) |
| 보상 확인 | `in_trash`인지 |

반쪽 페이지 처리:

- 이어 쓰기 도중 실패하면 어댑터가 그 페이지를 휴지통으로 보냅니다. 성공하면 `ToolError`(남은 것 없음)입니다.
- 휴지통 이동도 실패하면 `OutcomeUnknown`입니다. 이후 `find_existing`은 반쪽 페이지를 "완성"으로도 "없음"으로도
  돌려주지 않고 오류를 내므로, 실행은 `MANUAL_REQUIRED`가 되고 사람이 페이지를 확인해야 합니다.

### 9-3. Slack (알림)

| 항목 | 내용 |
|---|---|
| 인증 | 봇 토큰 `SLACK_BOT_TOKEN` |
| 권한 범위 | `chat:write`, `channels:history`(비공개 채널은 `groups:history`). 봇을 채널에 초대해야 함 |
| 입력 | 브리핑, Notion 보고서 주소, 채널 ID |
| 출력 | 메시지 `ts` |
| 메시지 내용 | 날짜, 분류별 건수, 제목 5건, Notion 링크, 교육용 안내, 마지막 줄 `run: <run_id>` |
| 변경 전 상태 | 해당 표식의 봇 메시지 없음 |
| 쓰기 | `chat.postMessage` 1번 |
| 성공 확인 | `conversations.history`에서 `ts`가 있고 삭제 표시가 아닌지 |
| 중복 확인 | 최근 메시지(200개씩 최대 50번)에서 표식을 찾음. 끝까지 못 보면 "모름"으로 오류 |
| timeout·재시도 | 8절 공통 규칙. Slack은 HTTP 200에 `ok:false`를 주므로, 거절이 확실한 오류 코드 목록 밖의 쓰기 오류는 `OutcomeUnknown` |
| 보상 | `chat.delete` (`message_not_found`는 성공으로 봄) |
| 보상 확인 | `ts`가 조회되지 않는지 |

Slack이 마지막 단계이므로 Slack 메시지의 보상은 `verify`에서 이상이 발견된 경우에만 실행됩니다.

## 10. 감사로그

한 줄에 JSON 1개입니다. `ts`(KST), `run_id`, `event_key`, `node`와 필요할 때
`transition`, `tool`, `operation`, `retries`, `target`, `external_id`, `result`, `error`, `duration_ms`,
`decision`, `approver`, `compensation`을 남깁니다.

- 키·토큰 모양의 문자열은 `***`로 가리고, 대상의 긴 ID는 앞 4자리만 남깁니다.
- 추가만 하며 이전 줄을 고치지 않습니다. 위변조 방지 장치는 아닙니다.
- 줄마다의 별도 이벤트 ID는 없습니다. 실행은 `run_id`, `event_key`로 묶습니다.
