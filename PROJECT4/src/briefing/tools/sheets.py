"""Google Sheets 원장과 기사 저장.

- ledger 탭: run_id, date, status, item_count, updated_at (실행 1번에 1행)
- articles 탭: 기사 1건에 1행. 나중에 섹션·섹터별로 걸러 DB처럼 쓴다. 열은 ARTICLE_HEADER.

행은 지우지 않는다. 보상은 status를 CANCELLED로 바꾸는 것이다.
"""
import json
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import quote

import httpx
import jwt

from briefing.config import ROOT, env
from briefing.models import Briefing, ExternalRef
from briefing.ports import OutcomeUnknown, ToolError
from briefing.tools.base import read_json, require, send

TOKEN_URL = "https://oauth2.googleapis.com/token"
API = "https://sheets.googleapis.com/v4/spreadsheets"
SCOPE = "https://www.googleapis.com/auth/spreadsheets"
RECORDED = "RECORDED"
CANCELLED = "CANCELLED"
KST = timezone(timedelta(hours=9))
ARTICLE_HEADER = ["run_id", "date", "status", "section", "sector", "headline", "summary", "market_note",
                  "evidence", "score", "links", "updated_at"]
SECTION_NAMES = {"MACRO": "경제뉴스", "REALESTATE": "부동산", "DEAL": "금융권 단건",
                 "LISTED": "상장사", "UNLISTED": "비상장사"}


def article_rows(run_id: str, briefing: Briefing) -> list[list]:
    now = _now()
    return [[run_id, briefing.date, RECORDED, SECTION_NAMES.get(item.category.value, item.category.value),
             item.sector, item.headline, item.summary, item.market_note, item.evidence.value, item.score,
             "\n".join(item.sources), now] for item in briefing.items]


def _now() -> str:
    return datetime.now(KST).isoformat(timespec="seconds")


class SheetsStep:
    name = "sheets"

    def __init__(self, transport: httpx.AsyncBaseTransport | None = None):
        self._transport = transport
        self._token = ""
        self._token_expires = 0.0
        self._has_articles_tab = False

    async def find_existing(self, run_id: str) -> ExternalRef | None:
        """취소되지 않은 행이 원장이나 기사 탭에 있을 때만 돌려준다."""
        if await self._active_rows(run_id) or await self._active_articles(run_id):
            return self._ref(run_id)
        return None

    async def execute(self, run_id: str, briefing: Briefing, refs: dict[str, ExternalRef]) -> ExternalRef:
        await self._ensure_articles_tab()
        await self._append(self._range_url("A:E"), [[run_id, briefing.date, RECORDED, len(briefing.items), _now()]])
        try:
            await self.write_articles(run_id, briefing)
        except ToolError as error:
            # 원장 행은 이미 썼다. '외부 변경 없음'으로 처리되면 안 되므로 결과 불명으로 올린다.
            raise OutcomeUnknown(f"Google Sheets 기사 행 쓰기 실패: {error}") from None
        return self._ref(run_id)

    async def write_articles(self, run_id: str, briefing: Briefing) -> None:
        await self._ensure_articles_tab()
        if briefing.items:
            await self._append(self._range_url("A:L", self._articles_tab()), article_rows(run_id, briefing))

    async def verify(self, ref: ExternalRef) -> bool:
        """원장 행이 있고, 원장의 건수만큼 기사 행이 있어야 온전하다."""
        rows = await self._rows(self._range_url("A:E"))
        ledger = [row for row in rows if row and row[0] == ref.id and (len(row) < 3 or row[2] != CANCELLED)]
        if not ledger:
            return False
        expected = int(ledger[-1][3]) if len(ledger[-1]) > 3 else 0
        return len(await self._active_articles(ref.id)) >= expected

    async def compensate(self, ref: ExternalRef) -> None:
        for number in await self._active_rows(ref.id):
            await self._call(
                "PUT",
                self._range_url(f"C{number}:E{number}"),
                write=True,
                params={"valueInputOption": "RAW"},
                # None(null) 칸은 바꾸지 않는다.
                json={"values": [[CANCELLED, None, _now()]]},
            )
        numbers = await self._active_articles(ref.id)
        if numbers:  # 한 번의 호출로 바꾼다(분당 쓰기 횟수 제한)
            tab = self._articles_tab().replace("'", "''")
            response = await self._call(
                "POST",
                f"{API}/{quote(require('GOOGLE_SHEET_ID'), safe='')}/values:batchUpdate",
                write=True,
                json={"valueInputOption": "RAW",
                      "data": [{"range": f"'{tab}'!C{n}", "values": [[CANCELLED]]} for n in numbers]},
            )
            read_json(response, "Google Sheets", write=True)

    async def is_compensated(self, ref: ExternalRef) -> bool:
        return not await self._active_rows(ref.id) and not await self._active_articles(ref.id)

    async def check_access(self) -> None:
        """읽기 전용 점검."""
        await self._call("GET", self._range_url("A1:E1"), write=False)

    def _ref(self, run_id: str) -> ExternalRef:
        sheet_id = require("GOOGLE_SHEET_ID")
        return ExternalRef(id=run_id, url=f"https://docs.google.com/spreadsheets/d/{sheet_id}")

    async def _active_rows(self, run_id: str) -> list[int]:
        """run_id가 같고 취소되지 않은 행 번호(1부터)."""
        return self._matching(await self._rows(self._range_url("A:E")), run_id)

    async def _active_articles(self, run_id: str) -> list[int]:
        if not await self._articles_tab_exists():
            return []
        return self._matching(await self._rows(self._range_url("A:C", self._articles_tab())), run_id)

    @staticmethod
    def _matching(rows: list, run_id: str) -> list[int]:
        return [
            number
            for number, row in enumerate(rows, start=1)
            if row and row[0] == run_id and (len(row) < 3 or row[2] != CANCELLED)
        ]

    async def _rows(self, url: str) -> list:
        response = await self._call("GET", url, write=False)
        return read_json(response, "Google Sheets", write=False).get("values", [])

    async def _append(self, url: str, rows: list[list]) -> None:
        response = await self._call(
            "POST",
            f"{url}:append",
            write=True,
            # RAW: 값이 수식으로 해석되지 않는다.
            params={"valueInputOption": "RAW", "insertDataOption": "INSERT_ROWS"},
            json={"values": rows},
        )
        read_json(response, "Google Sheets", write=True)

    @staticmethod
    def _articles_tab() -> str:
        return env("GOOGLE_SHEET_ARTICLES_TAB") or "articles"

    async def _articles_tab_exists(self) -> bool:
        if not self._has_articles_tab:
            url = f"{API}/{quote(require('GOOGLE_SHEET_ID'), safe='')}"
            response = await self._call("GET", url, write=False, params={"fields": "sheets.properties.title"})
            sheets = read_json(response, "Google Sheets", write=False).get("sheets", [])
            self._has_articles_tab = any(
                s.get("properties", {}).get("title") == self._articles_tab() for s in sheets)
        return self._has_articles_tab

    async def _ensure_articles_tab(self) -> None:
        """기사 탭이 없으면 만들고 머리글을 쓴다."""
        if await self._articles_tab_exists():
            return
        url = f"{API}/{quote(require('GOOGLE_SHEET_ID'), safe='')}:batchUpdate"
        response = await self._call("POST", url, write=True, json={
            "requests": [{"addSheet": {"properties": {"title": self._articles_tab(),
                                                      "gridProperties": {"frozenRowCount": 1}}}}]})
        read_json(response, "Google Sheets", write=True)
        self._has_articles_tab = True
        await self._append(self._range_url("A:L", self._articles_tab()), [ARTICLE_HEADER])

    def _range_url(self, cells: str, tab: str = "") -> str:
        sheet_id = require("GOOGLE_SHEET_ID")
        tab = (tab or env("GOOGLE_SHEET_TAB") or "ledger").replace("'", "''")
        return f"{API}/{quote(sheet_id, safe='')}/values/{quote(f'{chr(39)}{tab}{chr(39)}!{cells}', safe='')}"

    async def _call(self, method: str, url: str, *, write: bool, **kwargs) -> httpx.Response:
        headers = {"Authorization": f"Bearer {await self._access_token()}"}
        return await send(
            self._transport, "Google Sheets", method, url, write=write, headers=headers, **kwargs
        )

    async def _access_token(self) -> str:
        """서비스 계정 키로 JWT를 서명해 access token을 받는다."""
        if self._token and time.time() < self._token_expires:
            return self._token
        assertion = self._signed_jwt()
        # 토큰 발급은 시트를 바꾸지 않으므로 읽기로 취급한다.
        response = await send(
            self._transport,
            "Google 로그인",
            "POST",
            TOKEN_URL,
            write=False,
            data={"grant_type": "urn:ietf:params:oauth:grant-type:jwt-bearer", "assertion": assertion},
        )
        data = read_json(response, "Google 로그인", write=False)
        if not data.get("access_token"):
            raise ToolError("Google 로그인: access token을 받지 못했습니다.")
        self._token = data["access_token"]
        self._token_expires = time.time() + int(data.get("expires_in", 3600)) - 60
        return self._token

    def _signed_jwt(self) -> str:
        path = Path(require("GOOGLE_SERVICE_ACCOUNT_FILE"))
        if not path.is_absolute():
            path = ROOT / path
        try:
            account = json.loads(path.read_text(encoding="utf-8"))
            now = int(time.time())
            claims = {
                "iss": account["client_email"],
                "scope": SCOPE,
                "aud": TOKEN_URL,
                "iat": now,
                "exp": now + 3600,
            }
            return jwt.encode(
                claims,
                account["private_key"],
                algorithm="RS256",
                headers={"kid": account.get("private_key_id", "")},
            )
        except Exception:  # 원인 메시지에 키 내용이 섞일 수 있어 버린다.
            raise ToolError(
                "GOOGLE_SERVICE_ACCOUNT_FILE 의 서비스 계정 JSON 파일을 읽을 수 없습니다. "
                "경로와 파일 내용을 확인해 주세요."
            ) from None
