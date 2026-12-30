# 금융 뉴스 브리핑 오케스트레이션 (프로젝트 4)

매일 금융 뉴스를 모아 분류·요약하고, **사람이 승인한 뒤에만** Google Sheets, Notion, Slack에 기록·게시합니다.
중간에 실패하면 이미 만든 것을 되돌리고(보상), 결과를 알 수 없으면 사람에게 넘깁니다(MANUAL_REQUIRED).

```
RSS 수집 → 거르기 → LLM 분류·요약 → [사람 승인] → Sheets → Notion → Slack → 결과 확인
```

## 시연 영상

▶ **[시연 영상 보기 (약 1분, MP4)](docs/demo.mp4)**

새 브리핑 생성 → 승인 대기 → 내용 확인(시장 수치, 기사, 인사이트, 공시·일정) → 확인 창 → 게시 완료 순서입니다.
화면의 데이터는 2026-12-30 실제 수집 결과이고, **게시 단계는 시연용 가짜 도구**라 실제 Sheets·Notion·Slack에는 쓰지 않았습니다.
실제 서비스 게시 기록은 [결과 보고서](report.md)와 `docs/evidence/`에 있습니다.

## 브리핑 구성 (2026-12-30 콘텐츠 개선)

1 아침 주요 경제뉴스 · 2 부동산 · 3 금융권 단건(PEF·M&A·인사·규제) · 4 상장사 섹터 데일리 · 5 비상장사 섹터 데일리 ·
6 모닝브리핑 수치 · 7 앞으로의 일정 · 8 오늘의 인사이트

LangGraph 그래프, 사람 승인, 보상, 감사로그, 도구 계약은 그대로이고 출처·선별 규칙·분류·인사이트만 바꿨습니다.
바꾼 이유, 출처 확인 결과, 한계는 [docs/content_upgrade.md](docs/content_upgrade.md)에 있습니다.
발표 자료(`docs/presentation/`)는 개선 전 버전 기준입니다.

## 현재 검증 상태 (2026-12-30)

| 항목 | 상태 |
|---|---|
| 단위·시나리오 시험 92개 (가짜 도구) | 통과 ([출력](docs/evidence/unit_tests_20261230_v4.txt), 에이전트 실행) |
| 콘텐츠 개선 후 실제 게시 | 2026-12-30 1회, 사람이 승인, 54건 ([감사로그](docs/evidence/real_run_v2_audit.jsonl)) |
| 실제 PostgreSQL + 가짜 도구 연기 시험(smoke), 서버 재시작 후 재개 포함 | 2026-12-29 에이전트 실행 ([기록](docs/evidence/smoke_run.txt)) |
| 예약 실행 1회 (가짜 도구) | 2026-12-29 에이전트 실행 ([감사로그](docs/evidence/smoke_audit.jsonl)) |
| 실제 Google Sheets / Notion / Slack / LLM 실행 | 정상 게시 2회([수동](docs/evidence/real_run_result.json), [예약](docs/evidence/real_scheduled_run.json)), 보상 1회([기록](docs/evidence/real_failure_result.json)), 거절·중복·권한([기록](docs/evidence/real_reject_dup_auth.json)) |
| 실제 서비스를 연결한 예약 실행 | 2026-12-30 1회 ([감사로그](docs/evidence/real_scheduled_audit.jsonl)) |

자세한 내용은 [report.md](report.md)를 보세요.

## 문서

| 문서 | 내용 |
|---|---|
| [docs/problem.md](docs/problem.md) | 문제, 자동화 범위, 성공 기준, 승인·보상 정책 |
| [docs/architecture.md](docs/architecture.md) | 그래프, 상태, 도구 계약 |
| [docs/runbook.md](docs/runbook.md) | 운영, 장애 대응, 수동 복구 |
| [docs/setup_accounts.md](docs/setup_accounts.md) | 세 서비스의 테스트 계정 준비 |
| [docs/scenarios_plan.md](docs/scenarios_plan.md) | T1~T8 예상 결과 |
| [report.md](report.md) | 시험 결과, 지표, 한계 |
| [docs/content_upgrade.md](docs/content_upgrade.md) | 콘텐츠 개선 기록, 누적 분석 방법, `calendar.csv` 일정 입력 |
| [contributions.md](contributions.md) | 기여 기록 |

## 1. 준비물

- Windows PowerShell
- Python 3.13, [uv](https://docs.astral.sh/uv/)
- Docker Desktop (PostgreSQL 실행용)
- 테스트용 Google Sheets, Notion 페이지, Slack 채널, OpenAI API 키

## 2. 설치

아래 명령은 모두 프로젝트 폴더에서 실행합니다.

```powershell
cd $HOME\ax_study\PROJECT4   # 다른 곳에 받았다면 그 폴더 경로
```

패키지 설치:

```powershell
uv sync
```

> **처음 설치하는 PC에서는 `--offline` 없이 `uv sync`를 실행해야 합니다.** 패키지를 내려받아야 하기 때문입니다.
> 이미 설치를 마친 PC에서는 아래 명령들처럼 `uv run --offline`을 씁니다.

설정 파일 만들기 (이미 있으면 덮어쓰지 않습니다):

```powershell
if (-not (Test-Path .env)) { Copy-Item .env.example .env }
New-Item -ItemType Directory -Force secrets
notepad .env
```

값을 채우는 방법은 [docs/setup_accounts.md](docs/setup_accounts.md)에 있습니다. `.env`와 `secrets/`는 git에 올리지 않습니다.

| 변수 | 뜻 | 비워 두면 |
|---|---|---|
| `OPENAI_API_KEY` | LLM 키 | 수집 단계가 실패(FAILED) |
| `LLM_MODEL`, `REASONING_EFFORT` | 모델, 추론 강도 | `gpt-6-luna`, `low` |
| `APPROVER_ID` | 감사로그에 남는 승인자 이름 | `student` |
| `APPROVER_TOKEN` | API·승인 화면 비밀번호 | 모든 API 요청을 503으로 거절 |
| `GOOGLE_SERVICE_ACCOUNT_FILE`, `GOOGLE_SHEET_ID`, `GOOGLE_SHEET_TAB` | 원장 시트 | 원장 단계 실패 |
| `GOOGLE_SHEET_ARTICLES_TAB` | 기사 1건당 1행을 쌓는 탭(없으면 자동 생성) | `articles` |
| `ECOS_API_KEY`, `DATA_GO_KR_KEY`, `DART_API_KEY`, `FRED_API_KEY` | (선택) 국내 금리·지수·금, 상장사 공시, 지표 발표일. 없으면 해당 항목만 건너뜀 | 비워 둠 |
| `NOTION_TOKEN`, `NOTION_PARENT_PAGE_ID` | 보고서를 만들 곳 | Notion 단계 실패 |
| `SLACK_BOT_TOKEN`, `SLACK_CHANNEL_ID` | 게시할 채널 | Slack 단계 실패 |
| `SCHEDULE_TIME` | 매일 실행 시각(한국 시간, `HH:MM`) | 예약 실행 끔 |
| `DATABASE_URL` | 승인 대기 상태를 저장할 PostgreSQL | 메모리에 저장(서버를 끄면 사라짐) |
| `WATCH_KEYWORDS` | 관심 키워드(쉼표 구분) | 관심 키워드 표시 없음 |

## 3. 시험 실행 (외부 계정 불필요)

```powershell
uv run --offline python -m unittest discover -s tests -t .
```

마지막에 `Ran 92 tests` 와 `OK`가 나오면 정상입니다. 중간의 `[FAULT 주입]` 문구는 의도한 실패 시험입니다.

## 4. 실행

### 4-1. PostgreSQL 켜기 (포트 5434)

Docker Desktop을 먼저 켭니다.

```powershell
docker compose up -d db
docker compose ps
```

PostgreSQL은 `127.0.0.1:5434`에서만 열립니다. 처음에는 이미지를 내려받습니다.

### 4-2. 도구 접근 점검 (읽기만 함)

```powershell
$env:PYTHONPATH="src"; uv run --offline python -m briefing.tools.check; Remove-Item Env:PYTHONPATH
```

`sheets: OK`, `notion: OK`, `slack: OK`를 확인합니다. 쓰기 권한까지는 확인하지 않습니다.

### 4-3. 서버 켜기

```powershell
uv run --offline uvicorn briefing.app:app --app-dir src --host 127.0.0.1 --port 8000 --loop asyncio:SelectorEventLoop
```

- `--loop asyncio:SelectorEventLoop`를 꼭 넣습니다. Windows에서 PostgreSQL 연결에 필요합니다.
- `--host 0.0.0.0`으로 열지 않습니다. 이 앱은 본인 PC 전용입니다.
- 서버는 **1개만** 켭니다.

### 4-4. 실행하고 승인하기

1. 브라우저에서 <http://127.0.0.1:8000/review> 를 엽니다.
2. 승인 토큰(`.env`의 `APPROVER_TOKEN`)을 입력하고 **연결**을 누릅니다. 승인 대기 실행이 있으면 바로 열립니다.
   새로 만들려면 **오늘 브리핑 만들기**를 누릅니다(3~4분).
3. 상태가 **승인 대기**면 주의 사항, 기사와 출처, **인사이트**, **게시 대상·결과** 탭을 읽습니다.
4. **승인하고 게시** 또는 **거절**을 누르고, 확인 창에서 한 번 더 확인합니다.
   게시에 성공한 뒤에는 화면에서 되돌릴 수 없습니다.

같은 날짜에는 실행이 1개만 만들어집니다. 다시 시험하려면 `slot`을 붙입니다(영문, 숫자, `_`, `-`, 20자까지).
서버를 켠 창이 아닌 **다른 PowerShell 창**에서 실행합니다.

```powershell
$secure = Read-Host -AsSecureString "승인 토큰"
$headers = @{ "X-Approver-Token" = [System.Net.NetworkCredential]::new("", $secure).Password }
(Invoke-RestMethod -Method Post -Uri http://127.0.0.1:8000/v1/runs -Headers $headers -ContentType "application/json" -Body '{"slot":"demo1"}').run_id
```

출력된 `run_id`를 승인 화면에 붙여 넣고 **조회**를 누릅니다.

## 5. 종료

```powershell
# 서버: 서버를 켠 창에서 Ctrl+C
# 데이터베이스:
docker compose stop db
```

`docker compose down -v`는 저장된 승인 대기 상태까지 지우므로 평소에는 쓰지 않습니다.

## 6. 알아 둘 한계

- 쓰기 결과를 알 수 없으면 다시 보내지 않고 `MANUAL_REQUIRED`로 끝납니다. 이때 **앞 단계에서 이미 만든 것도 자동으로 되돌리지 않습니다.**
  사람이 [runbook](docs/runbook.md)에 따라 정리해야 합니다.
- 개발 PC에서 `WinError 10014` 오류가 가끔 무작위로 발생합니다. 프로젝트 코드 없이 Python의 `socket.socketpair()`만
  반복해도 나므로 PC 환경 문제로 보이며, 정확한 원인은 모릅니다. 시험 코드(`tests/__init__.py`)는 다시 시도해 넘기지만,
  서버에는 적용하지 않았으므로 서버를 켜다 실패하면 다시 켭니다.
- 서버 프로세스 1개를 전제로 하며, 외부 시스템 사이의 Exactly-once(정확히 한 번)는 보장하지 않습니다.
- 감사로그(`logs/audit.jsonl`)는 실습용이며 위변조를 막지 않습니다.
- 교육용 자료이며 투자 권유가 아닙니다.

## 폴더 구조

```
src/briefing/
  app.py          FastAPI 앱, 승인 API, 승인자 인증
  collect/        RSS 수집, 거르기, LLM 분류
  flow/           LangGraph 그래프, 실행·승인·예약, 감사로그, 저장소, 실패 주입
  tools/          Sheets, Notion, Slack 어댑터와 접근 점검
  models.py, ports.py, config.py   공용 형식과 계약
tests/            단위·시나리오 시험
docs/             문제, 구조, 운영 문서
```
