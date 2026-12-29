"""SQLite 저장소: 중복 이벤트, 중복 승인, '쓰기를 보냈을 수 있음' 표시를 원자적으로 관리한다."""
import sqlite3
from contextlib import closing
from datetime import datetime
from pathlib import Path

from briefing.flow.audit import KST

SCHEMA = """
CREATE TABLE IF NOT EXISTS runs (
    run_id TEXT PRIMARY KEY, event_key TEXT NOT NULL UNIQUE, status TEXT NOT NULL, created_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS approvals (
    run_id TEXT PRIMARY KEY, action TEXT NOT NULL, approver_id TEXT NOT NULL, comment TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS intents (run_id TEXT, step TEXT, PRIMARY KEY (run_id, step));
"""


class Store:
    def __init__(self, path: Path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with closing(sqlite3.connect(self.path)) as db:
            db.executescript(SCHEMA)

    def _run(self, sql: str, args: tuple = ()) -> tuple[list[dict], int]:
        with closing(sqlite3.connect(self.path, timeout=10)) as db:
            db.row_factory = sqlite3.Row
            with db:  # 한 트랜잭션
                cursor = db.execute(sql, args)
                return [dict(row) for row in cursor.fetchall()], cursor.rowcount

    def create_run(self, run_id: str, event_key: str) -> tuple[dict, bool]:
        """같은 event_key가 있으면 기존 실행을 돌려준다. (실행, 새로 만들었는지)"""
        _, count = self._run(
            "INSERT OR IGNORE INTO runs VALUES (?, ?, 'RECEIVED', ?)",
            (run_id, event_key, datetime.now(KST).isoformat(timespec="seconds")),
        )
        rows, _ = self._run("SELECT * FROM runs WHERE event_key = ?", (event_key,))
        return rows[0], count == 1

    def get_run(self, run_id: str) -> dict | None:
        rows, _ = self._run("SELECT * FROM runs WHERE run_id = ?", (run_id,))
        return rows[0] if rows else None

    def all_runs(self) -> list[dict]:
        return self._run("SELECT * FROM runs ORDER BY created_at")[0]

    def set_status(self, run_id: str, status: str) -> None:
        self._run("UPDATE runs SET status = ? WHERE run_id = ?", (status, run_id))

    def claim_approval(self, run_id: str, action: str, approver_id: str, comment: str) -> bool:
        """처음 들어온 결정만 저장한다."""
        _, count = self._run("INSERT OR IGNORE INTO approvals VALUES (?, ?, ?, ?)",
                             (run_id, action, approver_id, comment))
        return count == 1

    def get_approval(self, run_id: str) -> dict | None:
        rows, _ = self._run("SELECT * FROM approvals WHERE run_id = ?", (run_id,))
        return rows[0] if rows else None

    def set_intent(self, run_id: str, step: str) -> bool:
        """쓰기 권한을 원자적으로 얻는다. 이미 표시가 있으면 False."""
        return self._run("INSERT OR IGNORE INTO intents VALUES (?, ?)", (run_id, step))[1] == 1

    def clear_intent(self, run_id: str, step: str) -> None:
        self._run("DELETE FROM intents WHERE run_id = ? AND step = ?", (run_id, step))

    def has_intent(self, run_id: str, step: str) -> bool:
        return bool(self._run("SELECT 1 FROM intents WHERE run_id = ? AND step = ?", (run_id, step))[0])
