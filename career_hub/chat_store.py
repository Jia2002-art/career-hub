"""对话会话与消息持久化（独立 SQLite，零第三方依赖）。"""

from __future__ import annotations

import json
import sqlite3
import uuid
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path
from typing import Any, Iterator

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_CHAT_DB = ROOT / "data" / "chat.db"

SCHEMA = """
CREATE TABLE IF NOT EXISTS chat_sessions (
    id TEXT PRIMARY KEY,
    title TEXT NOT NULL DEFAULT '新对话',
    created_at TEXT,
    updated_at TEXT
);
CREATE TABLE IF NOT EXISTS chat_messages (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    session_id TEXT NOT NULL,
    role TEXT NOT NULL,
    content TEXT NOT NULL DEFAULT '',
    tool_name TEXT NOT NULL DEFAULT '',
    tool_args TEXT NOT NULL DEFAULT '',
    tool_result TEXT NOT NULL DEFAULT '',
    pending TEXT NOT NULL DEFAULT '',
    status TEXT NOT NULL DEFAULT '',
    created_at TEXT
);
CREATE INDEX IF NOT EXISTS idx_chat_messages_session ON chat_messages(session_id, id);
"""

JSON_FIELDS = ("tool_args", "tool_result", "pending")


class ChatStore:
    def __init__(self, db_path: Path = DEFAULT_CHAT_DB) -> None:
        self.db_path = db_path
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        with self._connection() as conn:
            conn.executescript(SCHEMA)

    @contextmanager
    def _connection(self) -> Iterator[sqlite3.Connection]:
        conn = sqlite3.connect(self.db_path)
        conn.row_factory = sqlite3.Row
        try:
            with conn:
                yield conn
        finally:
            conn.close()

    def create_session(self, title: str = "新对话") -> dict[str, Any]:
        sid = uuid.uuid4().hex[:12]
        now = datetime.now().isoformat(timespec="seconds")
        with self._connection() as conn:
            conn.execute(
                "INSERT INTO chat_sessions (id, title, created_at, updated_at) VALUES (?,?,?,?)",
                (sid, title or "新对话", now, now),
            )
        return {"id": sid, "title": title or "新对话", "created_at": now, "updated_at": now}

    def list_sessions(self) -> list[dict[str, Any]]:
        with self._connection() as conn:
            rows = conn.execute(
                "SELECT * FROM chat_sessions ORDER BY updated_at DESC, rowid DESC"
            ).fetchall()
            out = []
            for row in rows:
                d = dict(row)
                last = conn.execute(
                    "SELECT content, role FROM chat_messages WHERE session_id = ? ORDER BY id DESC LIMIT 1",
                    (d["id"],),
                ).fetchone()
                d["last_message"] = (last["content"] or "")[:80] if last else ""
                out.append(d)
            return out

    def get_session(self, session_id: str) -> dict[str, Any] | None:
        with self._connection() as conn:
            row = conn.execute("SELECT * FROM chat_sessions WHERE id = ?", (session_id,)).fetchone()
            return dict(row) if row else None

    def delete_session(self, session_id: str) -> bool:
        with self._connection() as conn:
            cur = conn.execute("DELETE FROM chat_sessions WHERE id = ?", (session_id,))
            conn.execute("DELETE FROM chat_messages WHERE session_id = ?", (session_id,))
            return cur.rowcount > 0

    def rename_session(self, session_id: str, title: str) -> dict[str, Any] | None:
        clean = (title or "").strip()[:48]
        if not clean:
            raise ValueError("会话标题不能为空")
        now = datetime.now().isoformat(timespec="seconds")
        with self._connection() as conn:
            cur = conn.execute(
                "UPDATE chat_sessions SET title = ?, updated_at = ? WHERE id = ?",
                (clean, now, session_id),
            )
            if cur.rowcount == 0:
                return None
            row = conn.execute("SELECT * FROM chat_sessions WHERE id = ?", (session_id,)).fetchone()
            return dict(row) if row else None

    def append_message(self, session_id: str, role: str, content: str = "", **extra: Any) -> dict[str, Any]:
        now = datetime.now().isoformat(timespec="seconds")
        record = {
            "role": role,
            "content": content,
            "tool_name": extra.get("tool_name", ""),
            "tool_args": extra.get("tool_args"),
            "tool_result": extra.get("tool_result"),
            "pending": extra.get("pending"),
            "status": extra.get("status", ""),
            "created_at": now,
        }
        for key in JSON_FIELDS:
            val = record[key]
            if val is not None and not isinstance(val, str):
                record[key] = json.dumps(val, ensure_ascii=False)
            record[key] = record[key] or ""
        with self._connection() as conn:
            cur = conn.execute(
                """INSERT INTO chat_messages
                   (session_id, role, content, tool_name, tool_args, tool_result, pending, status, created_at)
                   VALUES (?,?,?,?,?,?,?,?,?)""",
                (
                    session_id, record["role"], record["content"], record["tool_name"],
                    record["tool_args"], record["tool_result"], record["pending"],
                    record["status"], record["created_at"],
                ),
            )
            record["id"] = int(cur.lastrowid)
            record["session_id"] = session_id
            if role == "user":
                first = conn.execute(
                    "SELECT COUNT(*) AS n FROM chat_messages WHERE session_id = ? AND role = 'user'",
                    (session_id,),
                ).fetchone()["n"]
                if first == 1:
                    title = " ".join(content.split())[:30] or "新对话"
                    conn.execute(
                        "UPDATE chat_sessions SET title = ?, updated_at = ? WHERE id = ?",
                        (title, now, session_id),
                    )
            else:
                conn.execute("UPDATE chat_sessions SET updated_at = ? WHERE id = ?", (now, session_id))
        return self._decode(record)

    def set_status(self, session_id: str, message_id: int, status: str) -> None:
        with self._connection() as conn:
            conn.execute(
                "UPDATE chat_messages SET status = ? WHERE id = ? AND session_id = ?",
                (status, message_id, session_id),
            )

    def set_pending(self, session_id: str, message_id: int, pending: dict[str, Any]) -> None:
        with self._connection() as conn:
            conn.execute(
                "UPDATE chat_messages SET pending = ? WHERE id = ? AND session_id = ?",
                (json.dumps(pending, ensure_ascii=False), message_id, session_id),
            )

    def messages(self, session_id: str, limit: int = 100) -> list[dict[str, Any]]:
        with self._connection() as conn:
            rows = conn.execute(
                "SELECT * FROM chat_messages WHERE session_id = ? ORDER BY id DESC LIMIT ?",
                (session_id, limit),
            ).fetchall()
            return [self._decode(dict(r)) for r in reversed(rows)]

    def pending_message(self, session_id: str) -> dict[str, Any] | None:
        with self._connection() as conn:
            row = conn.execute(
                """SELECT * FROM chat_messages
                   WHERE session_id = ? AND status = 'pending' AND pending != ''
                   ORDER BY id DESC LIMIT 1""",
                (session_id,),
            ).fetchone()
            return self._decode(dict(row)) if row else None

    @staticmethod
    def _decode(record: dict[str, Any]) -> dict[str, Any]:
        for key in JSON_FIELDS:
            val = record.get(key)
            if val:
                try:
                    record[key] = json.loads(val)
                except (json.JSONDecodeError, TypeError):
                    pass
            else:
                record[key] = None
        return record
