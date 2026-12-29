# CH5. 워크플로우 오케스트레이션 및 멀티 에이전트 시스템

FastMCP 원격(SSE) 도구 서버와, 그 도구를 쓰는 LangGraph 오케스트레이션 서버입니다.

| 과제 | 위치 | 엔드포인트 |
|---|---|---|
| [공통] FastMCP SSE 서버 | [`mcp-server/`](mcp-server) | `http://localhost:8001/sse` |
| 스마트 여행 플래너 (HITL, Time Travel) | [`smart-planner/src/planner/`](smart-planner/src/planner) | `/v1/planner/*`, `/v1/slack/interactions` |
| 마케팅팀 (Supervisor) | [`smart-planner/src/marketing/`](smart-planner/src/marketing) | `/v1/marketing/campaigns` |
| 신사업본부 (Hierarchical Team) | [`smart-planner/src/business/`](smart-planner/src/business) | `/v1/business/projects` |
| 사내 규정 챗봇 (개요 페이지 항목) | [`../CH4/`](../CH4/README.md) | `/v1/chatbot/*` |

> **증빙 상태** (2026-12-29): 실제 `gpt-6-luna`, Docker PostgreSQL(`AsyncPostgresSaver`), 실제 Slack Webhook, Langfuse Cloud로 실행했습니다. 전체 흐름: [HTTP 응답](smart-planner/docs/evidence/pg_http.txt), [서버 로그](smart-planner/docs/evidence/pg_app_server.log). 앱 재시작 후 승인 재개: [생성](smart-planner/docs/evidence/pg_http_persist_create.txt), [재개](smart-planner/docs/evidence/pg_http_persist_resume.txt), [체크포인트 테이블](smart-planner/docs/evidence/pg_checkpoints.txt). [Langfuse 트레이스 목록](smart-planner/docs/evidence/live_langfuse_traces.txt)(MemorySaver 실행분), [Slack 도구 호출](mcp-server/docs/evidence/slack_live.txt). Postman, Swagger, 서버 로그, Slack, Langfuse 화면은 [10. 실행 화면 캡처](#10-실행-화면-캡처)에 있습니다. Slack 버튼 클릭은 모의 호출입니다. 5.1, 5.2의 텍스트 출력은 이전 실행 결과입니다.

## 1. 구조

```
CH5/
  mcp-server/
    src/server.py            FastMCP("CommonMCPServer"), transport="sse"
    src/tools/               budget.py, weather.py, slack.py, __init__.py(register_all_tools)
  smart-planner/
    docker-compose.yml       PostgreSQL (pgvector/pg16, planner_db)
    src/main.py              lifespan(DB 풀), 예외 처리기, 라우터 4개
    src/shared/              config, logger, APIResponse[T], 예외, DB, LLM, 원격 MCP, Langfuse
    src/wiring/              DI (dependency_overrides)
    src/planner|marketing|business/
      domain/                상태, enum, Protocol(포트)
      infrastructure/        LangGraph 노드·그래프·엔진 (어댑터)
      application/           유스케이스
      presentation/          라우터, DTO
```

## 2. 설치와 실행 (Windows PowerShell)

필요한 것: Python 3.13, uv, Docker Desktop.

`.env`는 각 프로젝트의 `.env.example`을 보고 만듭니다. 이미 `.env`가 있으면 덮어쓰지 말고 빠진 줄만 추가합니다.

| 파일 | 키 |
|---|---|
| `mcp-server/.env` | `SLACK_WEBHOOK_URL`, `MCP_HOST`, `MCP_PORT` |
| `smart-planner/.env` | `OPENAI_API_KEY`, `LLM_MODEL`, `REASONING_EFFORT`, `DATABASE_URL`, `REMOTE_MCP_SSE_URL`, `LANGFUSE_PUBLIC_KEY`, `LANGFUSE_SECRET_KEY`, `LANGFUSE_BASE_URL` |

```powershell
# 터미널 1: MCP 서버 (8001)
cd $HOME\ax_study\CH5\mcp-server
uv sync
uv run python src/server.py

# 터미널 2: DB + 오케스트레이션 서버 (8000)
cd $HOME\ax_study\CH5\smart-planner
docker compose up -d
uv sync
uv run uvicorn main:app --app-dir src --port 8000 --loop asyncio:SelectorEventLoop
# Swagger UI: http://localhost:8000/docs
```

`--loop asyncio:SelectorEventLoop`는 Windows의 기본 이벤트 루프(Proactor)에서 psycopg 비동기 연결이 동작하지 않아 필요합니다.

테스트(API 키, DB 불필요. 각 프로젝트 폴더에서 실행):

```powershell
uv run python -m unittest discover -s tests -t .
```

결과: mcp-server 8개 통과([로그](mcp-server/docs/evidence/unit_tests.txt)), smart-planner 43개 통과([로그](smart-planner/docs/evidence/unit_tests.txt)).

## 3. API 예시

Swagger UI에서 그대로 붙여 넣으면 됩니다. `thread_id`, `project_id`는 매번 새 값을 쓰세요.

| 호출 | 요청 본문 |
|---|---|
| `POST /v1/planner/plans` (201) | `{"thread_id":"trip-001","city":"Gangneung","max_budget":250000,"prompt":"강릉 당일치기 일정을 4개 항목 이내로 짜줘."}` |
| `POST /v1/planner/plans/{thread_id}/approval` | `{"action":"MODIFY","comment":"점심 메뉴를 바꾸고 전체 일정을 다시 보여줘."}` (`APPROVE`, `REJECT`도 가능) |
| `POST /v1/slack/interactions` (form 필드 `payload`) | `{"user":{"name":"student"},"actions":[{"value":"{\"thread_id\":\"trip-001\",\"action\":\"APPROVE\"}"}]}` |
| `POST /v1/planner/plans/{thread_id}/rollback` | `{"steps_back":1,"override_instruction":"비가 온다고 가정하고 실내 위주로 바꿔줘."}` |
| `POST /v1/marketing/campaigns` (201) | `{"thread_id":"mkt-001","concept_theme":"성수동 레트로 디저트 팝업스토어"}` |
| `POST /v1/business/projects` (201) | `{"project_id":"biz-001","project_vision":"성수동 2030을 겨냥한 시그니처 디저트 팝업 런칭"}` |

`/v1/slack/interactions` 호출은 Slack 버튼 클릭을 흉내 낸 **모의 호출**입니다. 실제 버튼 콜백에는 공개 HTTPS 주소가 필요합니다.

## 4. Postman으로 MCP 서버 검증

1. 새 HTTP 요청 `GET http://localhost:8001/sse` 를 Send 합니다. 연결을 닫지 않습니다.
2. 첫 이벤트 `event: endpoint` 의 `data:` 값(예: `/messages/?session_id=...`)을 **그대로** 복사합니다.
3. 새 탭에서 `POST http://localhost:8001<복사한 값>`, Body는 raw JSON. 응답은 `202 Accepted`이고, 결과는 1번 탭의 SSE 스트림에 나옵니다.
4. 아래를 순서대로 보냅니다.

```json
{"jsonrpc":"2.0","id":1,"method":"initialize","params":{"protocolVersion":"2024-11-05","capabilities":{},"clientInfo":{"name":"PostmanClient","version":"1.0.0"}}}
```
```json
{"jsonrpc":"2.0","method":"notifications/initialized"}
```
```json
{"jsonrpc":"2.0","id":2,"method":"tools/list","params":{}}
```
```json
{"jsonrpc":"2.0","id":3,"method":"tools/call","params":{"name":"evaluate_budget","arguments":{"expenses":[{"name":"호텔","cost":120000},{"name":"식비","cost":60000}],"limit":150000}}}
```
```json
{"jsonrpc":"2.0","id":4,"method":"tools/call","params":{"name":"get_weather","arguments":{"city":"Gangneung"}}}
```
```json
{"jsonrpc":"2.0","id":5,"method":"tools/call","params":{"name":"send_slack_approval","arguments":{"task_title":"Postman HITL 연동 테스트","thread_id":"test_session_postman_001","metadata_fields":{"목적지":"강릉","예산 한도":"250,000원"},"summary_text":"Postman에서 직접 호출한 승인 요청 테스트 카드입니다."}}}
```

## 5. 실행 결과 (텍스트 증빙)

### 5.1 MCP 서버 (스크립트 클라이언트, Postman 아님)

전체: [기동 로그](mcp-server/docs/evidence/server_startup.log), [SSE 왕복](mcp-server/docs/evidence/sse_roundtrip.txt)

```
[12/29/26 11:04:51] INFO     Starting MCP server 'CommonMCPServer' with transport 'sse' on http://0.0.0.0:8001/sse
GET /sse -> 200
data: /messages/?session_id=ea56d93bb5e6472b8820e49bda3e9484
tools/list: ['evaluate_budget', 'get_weather', 'send_slack_approval']
tools/call evaluate_budget: {"total_cost":180000,"max_budget":150000.0,"remaining_budget":-30000.0,"is_exceeded":true,"item_count":2}
tools/call get_weather: {"city":"강릉시","condition":"CLEAR","rain_probability":0.0,"is_rainy":false}
tools/call send_slack_approval: {"success":false,"message":"SLACK_WEBHOOK_URL이 설정되지 않았습니다."}
```

마지막 줄은 Webhook이 없을 때의 폴백 동작입니다. 실제 Webhook 전송은 [slack_live.txt](mcp-server/docs/evidence/slack_live.txt)에 있고, 수신 화면은 [10.1](#101-mcp-서버-postman)에 있습니다.

### 5.2 통합 실행 (8001 + 8000, 실제 LLM, MemorySaver)

전체: [요청/응답](smart-planner/docs/evidence/smoke_http.txt), [8000 서버 로그](smart-planner/docs/evidence/smoke_app_server.log), [8001 서버 로그](smart-planner/docs/evidence/smoke_mcp_server.log)
(로그의 로컬 절대 경로는 `CH5\...`로 줄였습니다. 서버는 `MemorySaver`를 끼워 넣는 임시 실행 스크립트로 띄웠습니다.)

| 단계 | 결과 |
|---|---|
| 일정 생성 | 201, `WAITING_APPROVAL`, `is_interrupted: true` |
| `MODIFY` | 200, 다시 `WAITING_APPROVAL` |
| Slack interactions 승인(모의) | 200, `CONFIRMED` |
| 대기 중이 아닌 세션 승인 | 400, `현재 승인 대기 중인 세션이 아닙니다.` |
| `steps_back: 99` | 400, `되돌릴 체크포인트가 부족합니다. (저장된 스냅샷: 10개)` |
| rollback `steps_back: 1` | 200, 우천 가정 일정으로 분기 후 다시 `WAITING_APPROVAL` |
| `REJECT` | 200, `DRAFT` |
| 마케팅 | 201, `COMPLETED`, history 2건 |
| 신사업본부 | 201, `LAUNCH_READY` |

```
[Slack Remote Adapter] 알림 전송 실패 응답: {'success': False, 'error': 'ConnectError'}   <- 더미 Webhook이라 정상
[TimeTravel] 복원 목표 Checkpoint ID: 1f2032cf-b921-685e-8007-a7472ef83906
[Marketing Supervisor] 팀장 판단: next_worker=trend_researcher (이유: ...)
[Worker: Trend Researcher] 트렌드 분석 완료: ...
[Marketing Supervisor] 팀장 판단: next_worker=copywriter (이유: ...)
[Worker: Copywriter] 바이럴 카피 작성 완료: ...
[Marketing Supervisor] 팀장 판단: next_worker=FINISH (이유: ...)
[Top Headquarter] 본부장 지시: fnb_product_team (근거: ...)
[Hierarchy] 총괄 본부장 -> F&B 상품기획팀 서브그래프로 작업 위임
[Sub-Team: F&B Product] 메뉴 기획 및 원가 산정 완료: ## 시그니처 디저트: **성수 그린하우스 크랙돔** ...
[Hierarchy] F&B 상품기획팀 -> 총괄 본부장 복귀 (recipe_and_costing -> final_launch_spec)
[Top Headquarter] 본부장 지시: FINISH (근거: ...)
```

### 5.3 PostgreSQL 영속성 검증 (2026-12-29)

`docker compose`의 PostgreSQL에 `AsyncPostgresSaver`로 저장했습니다. 플래너(생성, 수정, 승인, 롤백, 반려), 마케팅, 비즈니스 흐름이 모두 동작했습니다.

| 확인 | 결과 |
|---|---|
| 기동 시 테이블 셋업 | `[DB] PostgresSaver 테이블 마이그레이션 완료` |
| 앱에서 일정 생성 후 프로세스 종료 | 201, `WAITING_APPROVAL` |
| 새 프로세스에서 같은 `thread_id` 승인 | 200, `CONFIRMED` |
| 저장 확인 | [pg_checkpoints.txt](smart-planner/docs/evidence/pg_checkpoints.txt) |

## 6. 각 패턴의 동작 원리

**MCP(SSE)**: 도구를 별도 서버에 두고 표준 JSON-RPC로 호출합니다. 클라이언트는 `GET /sse`로 응답 수신 통로를 열고, 받은 주소로 `POST`를 보냅니다. 결과는 SSE 통로로 돌아옵니다.

**LangGraph**: 상태(TypedDict)를 노드가 읽고 일부만 갱신합니다. 리듀서가 붙은 필드(`messages`, `review_comments`, `history`)는 덮어쓰지 않고 누적합니다. 조건부 엣지가 다음 노드를 고릅니다.

**도구 호출**: `planner` 노드의 LLM이 `tool_calls`를 내면 `tools`(ToolNode)가 MCP 도구를 실행하고 결과를 `planner`에 돌려줍니다. 도구 호출이 없으면 승인 필요 여부에 따라 `human_approval` 또는 종료로 갑니다.

```
planner -> tools -> planner -> human_approval --APPROVE/REJECT--> END
                                    └──────────MODIFY──────────> planner
```

**HITL**: `interrupt()`가 그 지점에서 실행을 멈추고, 상태는 체크포인터에 저장됩니다. 같은 `thread_id`로 `Command(resume=...)`를 보내면 `human_approval`이 처음부터 다시 실행되며 `interrupt()`가 그 값을 반환합니다. 예산 20만 원 이상, 비 예보, 수정 지시가 있는 경우에 승인을 받습니다.

**Time Travel**: 노드 실행 단계마다 체크포인트가 쌓입니다. `aget_state_history`(최신순)에서 `steps_back`번째의 `checkpoint_id`를 지정하고 새 지시를 넣으면, 그 시점에서 새 분기가 만들어집니다. 이전 기록은 지워지지 않습니다.

**Supervisor**: 팀장 LLM이 `with_structured_output`으로 `next_worker`를 정해진 3개 값 중 하나로 답합니다. 작업자는 끝나면 항상 팀장에게 돌아옵니다(Star 토폴로지). `iteration_count >= 5`면 강제 종료합니다.

**Hierarchical Team**: 본부 상태와 F&B 팀 상태를 따로 정의하고, 팀 그래프를 미리 컴파일합니다. 래퍼 노드가 `project_vision`을 `menu_task`로, 결과 `recipe_and_costing`을 `final_launch_spec`으로 바꿔 전달합니다. 그래서 상위와 하위는 서로의 필드를 모릅니다.

**계층 구조와 DI**: 애플리케이션 계층은 Protocol(포트)에만 의존하고, 실제 LangGraph/Slack 구현(어댑터)은 `wiring/`에서 `dependency_overrides`로 연결합니다.

## 7. 교안 코드 대비 변경점

| 변경 | 이유 |
|---|---|
| `server.py`, `tools/`를 `src/` 아래에 배치 | 교안 트리와 코드 라벨이 달라 채점표 기준 적용 |
| 날씨 예외 폴백에 `city` 추가 | 반환 필드 누락 방지 |
| Slack 예외는 예외 타입명만 반환 | 예외 메시지로 Webhook URL이 노출될 수 있음 |
| 날씨 결과가 비이면 `weather_risk=True` | 교안 코드에는 이 값을 켜는 곳이 없음 |
| 수정 지시를 반영한 안은 다시 승인, 반복 제한은 `review_comments < 4`, 재중단 시 Slack 재알림, comment 없는 `MODIFY`는 400 | 수정안이 승인 없이 확정되거나 루프가 일찍 끝나는 문제 |
| `REJECT` 결과는 `DRAFT` | 반려가 `CONFIRMED`로 반환됨 |
| rollback 후 다시 중단되면 `WAITING_APPROVAL` | 중단 상태인데 완료로 표시됨 |
| 도구 결과가 없는 시점, 빈 초기 상태로의 rollback은 400 | LLM 오류나 `KeyError` 발생 |
| `ToolNode(handle_tool_errors=True)` | MCP 서버 장애가 500과 미응답 tool_calls로 남지 않게 함 |
| 잘못된 Slack payload는 400 | 500 대신 표준 실패 응답 |
| `LANGFUSE_BASE_URL` 우선, 없으면 `LANGFUSE_HOST` | 교안 내 키 이름 불일치 |
| `python-multipart` 의존성 추가 | `Form()` 처리에 필요 |
| 텍스트 추출 시 text 블록만 병합 | 추론 블록이 출력에 섞임 |
| 본부장: 스펙이 있으면 `FINISH`, 없으면 위임 강제. 복귀 로그 추가. 빈 결과는 502 | 반복 위임, 빈 성공 응답, 복귀 흐름 추적 불가 |
| 마케팅, 본부의 체크포인트 `thread_id`에 `marketing:`, `business:` 접두 | 단일 DB에서 도메인 간 충돌 방지 |
| `wiring/__init__.py` 사용 | 교안 트리의 `init.py`와 코드가 다름 |
| DB 포트를 `127.0.0.1`에만 공개, `PLANNER_DB_PORT`로 변경 가능 | 로컬 보안, CH4 DB와 포트 충돌 |

## 8. 알려진 한계

- 날씨는 예보의 첫 시각(`hourly[0]`) 값이라 "현재" 날씨가 아닙니다. 지오코딩 결과가 없으면 `CLEAR`로 처리하므로 도시명은 영문을 권장합니다.
- `MODIFY` 후 LLM이 바뀐 부분만 답할 수 있습니다(5.2 실행에서 확인). 전체 일정이 필요하면 comment에 "전체 일정을 다시 보여줘"를 넣으세요.
- 마케팅에서 같은 `thread_id`를 다시 쓰면 이전 history가 남아 결과가 비어 502가 날 수 있습니다.
- Slack 요청 서명을 검증하지 않습니다. 서버를 외부에 노출하지 마세요. MCP 서버는 `MCP_HOST=0.0.0.0`이면 같은 네트워크에서 접근됩니다.
- Langfuse 키가 비어 있으면 서버 로그에 `Failed to export spans batch code: 401`이 찍힙니다. API 동작에는 영향이 없었습니다.

## 9. 사내 규정 챗봇 (CH4에서 구현)

코드와 실행 결과는 [`CH4/README.md`](../CH4/README.md)에 있습니다. CH5 작업에서 다시 실행하지는 않았습니다.

| 개요 페이지 항목 | CH4 상태 |
|---|---|
| 1. 청킹 크기별 프리뷰 API | 구현, 결과 텍스트와 이미지 있음 |
| 2. `PolicyMetadata`, SHA-256, `_fetch_existing_hashes` 증분 인덱싱 | 구현 |
| 3. 부서 필터, `score_threshold`, 구조화 출력 인용 | 구현 |
| 4. GitHub 커밋·푸시 | `origin/main`의 `CH4/`에 있음 |
| 5. 프리뷰, 인덱싱 1·2차 스킵 로그, 질의응답 캡처 | 프리뷰·2차·질의응답은 이미지 있음. 1차는 응답 JSON 텍스트만 있고, 인덱싱 서버 로그 줄은 README에 없음 |

## 10. 실행 화면 캡처

2026-12-29에 실행한 화면입니다.

### 10.1 MCP 서버 (Postman)

**MCP 서버 기동 (8001)**

![MCP 서버 기동 (8001)](docs/images/mcp_startup.png)

**GET /sse 연결과 endpoint 이벤트**

![GET /sse 연결과 endpoint 이벤트](docs/images/postman_1_sse.png)

**initialize 응답**

![initialize 응답](docs/images/postman_2_initialize.png)

**tools/list 응답 (앞부분)**

![tools/list 응답 (앞부분)](docs/images/postman_3_tools_list.png)

도구 3개의 이름이 모두 있는 응답 전문: [postman_tools_list.json](mcp-server/docs/evidence/postman_tools_list.json)

**evaluate_budget: 30,000원 초과**

![evaluate_budget: 30,000원 초과](docs/images/postman_4_budget.png)

**get_weather: 강릉**

![get_weather: 강릉](docs/images/postman_4_weather.png)

**send_slack_approval: 전송 성공**

![send_slack_approval: 전송 성공](docs/images/postman_4_slack.png)

**Slack에 도착한 카드**

![Slack에 도착한 카드](docs/images/slack_card_postman.png)

### 10.2 스마트 여행 플래너 (Swagger)

**8000 서버 기동과 PostgresSaver 마이그레이션**

![8000 서버 기동과 PostgresSaver 마이그레이션](docs/images/servers_8001_8000.png)

**일정 생성: 201, WAITING_APPROVAL**

![일정 생성: 201, WAITING_APPROVAL](docs/images/planner_create.webp)

**승인 요청 Slack 카드**

![승인 요청 Slack 카드](docs/images/slack_card_planner.png)

**interactions 승인(모의 호출): CONFIRMED**

![interactions 승인(모의 호출): CONFIRMED](docs/images/slack_approve.webp)

**rollback: 우천 가정으로 분기**

![rollback: 우천 가정으로 분기](docs/images/planner_rollback.webp)

**MODIFY: 점심 메뉴 변경 후 다시 승인 대기**

![MODIFY: 점심 메뉴 변경 후 다시 승인 대기](docs/images/planner_modify.png)

**REJECT: DRAFT**

![REJECT: DRAFT](docs/images/planner_reject.webp)

**대기 중이 아닌 세션: 400**

![대기 중이 아닌 세션: 400](docs/images/planner_error_400.webp)

### 10.3 마케팅팀 (Supervisor)

**캠페인 응답: 201, COMPLETED**

![캠페인 응답: 201, COMPLETED](docs/images/marketing_response.webp)

**팀장이 작업자에게 지시하는 로그**

![팀장이 작업자에게 지시하는 로그](docs/images/marketing_log.png)

**FINISH 판단과 201**

![FINISH 판단과 201](docs/images/marketing_log_2.png)

### 10.4 신사업본부 (Hierarchical Team)

**프로젝트 응답: 201, LAUNCH_READY**

![프로젝트 응답: 201, LAUNCH_READY](docs/images/business_response.webp)

**본부장 위임, 서브팀 복귀, FINISH 로그**

![본부장 위임, 서브팀 복귀, FINISH 로그](docs/images/business_log.png)

### 10.5 Langfuse 트레이스

**트레이스 목록**

![트레이스 목록](docs/images/langfuse_traces.webp)

**세션 ID와 태그**

![세션 ID와 태그](docs/images/langfuse_sessions_tags.webp)
