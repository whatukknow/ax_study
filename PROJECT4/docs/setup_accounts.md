# 계정 준비 안내 (Windows, 초보자용)

세 도구(Google Sheets, Notion, Slack)는 모두 **테스트용** 시트, 페이지, 채널을 새로 만들어 쓰세요.

화면의 메뉴와 버튼 이름은 서비스가 바꿀 수 있습니다. `(한글 표기 미확인)` 표시가 있는 곳은 공식 영문 문서로만
확인했거나 확인하지 못한 이름이니, 다르게 보이면 비슷한 뜻의 항목을 고르세요.

## 0. .env 파일 만들기

PowerShell에서 프로젝트 폴더로 이동한 뒤 실행합니다.

```powershell
cd $HOME\ax_study\PROJECT4   # 프로젝트를 받은 폴더
if (-not (Test-Path .env)) { Copy-Item .env.example .env }
New-Item -ItemType Directory -Force secrets
notepad .env
```

`.env`와 `secrets/` 안의 파일은 비밀값입니다. git에 올리거나, 화면을 캡처하거나, 채팅에 붙여 넣지 마세요.
(두 가지 모두 `.gitignore`에 들어 있습니다.)

## 1. Google Sheets

1. https://console.cloud.google.com 에 로그인하고, 위쪽 프로젝트 선택에서 **새 프로젝트**를 만듭니다.
2. 검색창에 `Google Sheets API`를 검색해 **사용(Enable)** 을 누릅니다. (한글 표기 미확인)
3. **IAM 및 관리자 > 서비스 계정 > 서비스 계정 만들기**. 이름만 정하면 되고, 프로젝트 역할은 주지 않아도 됩니다. (한글 표기 미확인, 영문: **IAM & Admin > Service Accounts > Create service account**)
4. 만든 서비스 계정을 눌러 **키 > 키 추가 > 새 키 만들기 > JSON**. 파일이 내려받아집니다. (한글 표기 미확인, 영문: **Keys > Add key > Create new key**)
   - 키 만들기가 막혀 있으면 조직 정책 때문일 수 있습니다. 개인 Google 계정으로 다시 해 보세요.
5. 파일 이름을 `google-service-account.json`으로 바꾸어 `PROJECT4\secrets\` 폴더로 옮깁니다.
   - `.env`: `GOOGLE_SERVICE_ACCOUNT_FILE=secrets/google-service-account.json`
6. https://sheets.google.com 에서 새 스프레드시트를 만듭니다.
7. 아래쪽 탭 이름을 `ledger`로 바꾸고, 첫 줄 A1부터 E1까지 다음을 입력합니다.
   `run_id` | `date` | `status` | `item_count` | `updated_at`
8. 오른쪽 위 **공유**에서 JSON 파일 안의 `client_email` 주소(`...iam.gserviceaccount.com`)를 추가하고 **편집자** 권한을 줍니다.
9. 주소창의 `https://docs.google.com/spreadsheets/d/여기부분/edit` 에서 `여기부분`이 시트 ID입니다.
   - `.env`: `GOOGLE_SHEET_ID=여기부분`
   - `.env`: `GOOGLE_SHEET_TAB=ledger`

## 2. Notion

1. https://app.notion.com/developers/connections 에 들어갑니다. (워크스페이스 소유자여야 합니다. 개인 워크스페이스면 됩니다.)
2. **Developer connections** 탭에서 **New connection** 을 누르고 이름을 정한 뒤, 인증 방식은 **API token** 을 골라 **Create connection** 을 누릅니다.
3. **Configuration** 탭에서 권한(capabilities)을 **읽기(Read), 업데이트(Update), 삽입(Insert)** 콘텐츠 모두 켭니다. (권한 항목의 정확한 표기 미확인)
4. 같은 탭의 **API token** 을 복사합니다.
   - `.env`: `NOTION_TOKEN=복사한값`
5. Notion에서 `브리핑 테스트` 같은 새 페이지를 만듭니다. 이 페이지 아래에 보고서가 생깁니다.
6. 그 페이지 오른쪽 위 **··· > 연결(Connections) > + 연결 추가(Add connection)** 에서 방금 만든 연결을 선택합니다. (한글 표기 미확인)
7. **··· > 링크 복사**(Copy link, 표기 미확인)를 합니다. 링크 끝(`?` 앞)의 32자리 영문/숫자가 페이지 ID입니다.
   - `.env`: `NOTION_PARENT_PAGE_ID=32자리값`

## 3. Slack

1. 테스트용 워크스페이스에서 테스트 채널(예: `#briefing-test`)을 만듭니다.
2. https://api.slack.com/apps 에서 **Create New App > From scratch**. 이름과 워크스페이스를 고릅니다. (`From scratch` 선택지는 미확인. 화면에 따라 `Pick features`일 수 있습니다.)
3. 왼쪽 **OAuth & Permissions > Scopes > Bot Token Scopes**에서 **Add an OAuth Scope** 로 추가합니다.
   - `chat:write` (게시, 삭제)
   - `channels:history` (공개 채널 조회). 비공개 채널이면 `groups:history`
4. 같은 화면 위쪽 **Install to Workspace** 를 누르고 허용합니다. 권한을 바꾸면 다시 설치해야 합니다.
5. **Bot User OAuth Token** (`xoxb-`로 시작)을 복사합니다.
   - `.env`: `SLACK_BOT_TOKEN=복사한값`
6. 테스트 채널에서 `/invite @앱이름` 을 입력해 봇을 초대합니다.
7. 채널 이름을 눌러 창 맨 아래의 **채널 ID**(`C`로 시작, 비공개 채널은 `G`일 수 있음)를 복사합니다. (위치 미확인)
   - `.env`: `SLACK_CHANNEL_ID=채널ID`

앱은 본인 워크스페이스 안에서만 쓰는 내부 앱으로 두세요. 외부에 배포한 앱은 메시지 조회 횟수 제한이 훨씬 엄격합니다.

## 4. 승인자 토큰

외부 서비스에서 받는 값이 아니라, 본인이 정하는 긴 임의 문자열입니다. 아래 명령으로 하나 만듭니다.

```powershell
uv run --offline python -c "import secrets; print(secrets.token_urlsafe(32))"
```

- `.env`: `APPROVER_ID=student`
- `.env`: `APPROVER_TOKEN=만든값`

## 5. 접근 점검

읽기만 하며 아무것도 만들거나 게시하지 않습니다. 비밀값도 출력하지 않습니다.

```powershell
cd $HOME\ax_study\PROJECT4; $env:PYTHONPATH="src"; uv run --offline python -m briefing.tools.check
```

`sheets: OK`, `notion: OK`, `slack: OK` 가 나오면 준비가 끝난 것입니다.
`실패`가 나오면 뒤의 설명을 확인하세요.

| 메시지 | 확인할 것 |
|---|---|
| 환경 변수 ... 비어 있습니다 | `.env`의 해당 줄 |
| Google Sheets 403 | 시트를 `client_email`에 공유했는지, Sheets API를 켰는지 |
| Google Sheets 400 | 탭 이름이 `GOOGLE_SHEET_TAB`과 같은지 |
| Notion 404 | 상위 페이지에 연결을 추가했는지 |
| Slack not_in_channel | 채널에 봇을 초대했는지 |
| Slack missing_scope | 권한 추가 후 다시 설치했는지 |
| 일부만 작성된 보고서 페이지 | 상위 페이지 아래에서 해당 run_id 페이지를 확인하고 휴지통으로 옮기기 |

점검은 읽기 권한만 확인합니다. 쓰기 권한(시트 편집자, Notion 삽입/업데이트, Slack `chat:write`)은
위 순서대로 설정했는지 직접 확인하고, 첫 실행에서 최종 확인하세요.
