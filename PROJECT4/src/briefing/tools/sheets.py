"""Google Sheets 원장. 열: run_id, date, status, item_count, updated_at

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
from briefing.ports import ToolError
from briefing.tools.base import read_json, require, send

TOKEN_URL = "https://oauth2.googleapis.com/token"
API = "https://sheets.googleapis.com/v4/spreadsheets"
SCOPE = "https://www.googleapis.com/auth/spreadsheets"
RECORDED = "RECORDED"
CANCELLED = "CANCELLED"
KST = timezone(timedelta(hours=9))


def _now() -> str:
    return datetime.now(KST).isoformat(timespec="seconds")


class SheetsStep:
    name = "sheets"

    def __init__(self, transport: httpx.AsyncBaseTransport | None = None):
        self._transport = transport
        self._token = ""
        self._token_expires = 0.0

    async def find_existing(self, run_id: str) -> ExternalRef | None:
        """취소되지 않은 행이 있을 때만 돌려준다."""
        return self._ref(run_id) if await self._active_rows(run_id) else None

    async def execute(self, run_id: str, briefing: Briefing, refs: dict[str, ExternalRef]) -> ExternalRef:
        row = [run_id, briefing.date, RECORDED, len(briefing.items), _now()]
        response = await self._call(
            "POST",
            f"{self._range_url('A:E')}:append",
            write=True,
            # RAW: 값이 수식으로 해석되지 않는다.
            params={"valueInputOption": "RAW", "insertDataOption": "INSERT_ROWS"},
            json={"values": [row]},
        )
        read_json(response, "Google Sheets", write=True)
        return self._ref(run_id)

    async def verify(self, ref: ExternalRef) -> bool:
        return bool(await self._active_rows(ref.id))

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

    async def is_compensated(self, ref: ExternalRef) -> bool:
        return not await self._active_rows(ref.id)

    async def check_access(self) -> None:
        """읽기 전용 점검."""
        await self._call("GET", self._range_url("A1:E1"), write=False)

    def _ref(self, run_id: str) -> ExternalRef:
        sheet_id = require("GOOGLE_SHEET_ID")
        return ExternalRef(id=run_id, url=f"https://docs.google.com/spreadsheets/d/{sheet_id}")

    async def _active_rows(self, run_id: str) -> list[int]:
        """run_id가 같고 취소되지 않은 행 번호(1부터)."""
        response = await self._call("GET", self._range_url("A:E"), write=False)
        rows = read_json(response, "Google Sheets", write=False).get("values", [])
        return [
            number
            for number, row in enumerate(rows, start=1)
            if row and row[0] == run_id and (len(row) < 3 or row[2] != CANCELLED)
        ]

    def _range_url(self, cells: str) -> str:
        sheet_id = require("GOOGLE_SHEET_ID")
        tab = (env("GOOGLE_SHEET_TAB") or "ledger").replace("'", "''")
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
