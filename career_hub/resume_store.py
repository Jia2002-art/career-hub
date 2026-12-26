"""简历与版本管理（SQLite）。

设计原则：
- 版本只增不改，回滚也生成新版本，保证历史可审计、可对比；
- 每份简历保存当前版本号，编辑即新增一版，不覆盖旧内容。
"""

from __future__ import annotations

import difflib
import sqlite3
import uuid
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path
from typing import Any

SCHEMA = """
CREATE TABLE IF NOT EXISTS resumes (
    id TEXT PRIMARY KEY,
    title TEXT NOT NULL,
    target_role TEXT DEFAULT '',
    current_version INTEGER DEFAULT 1,
    created_at TEXT,
    updated_at TEXT
);
CREATE TABLE IF NOT EXISTS resume_versions (
    id TEXT PRIMARY KEY,
    resume_id TEXT NOT NULL,
    version INTEGER NOT NULL,
    content TEXT NOT NULL,
    note TEXT DEFAULT '',
    created_at TEXT,
    UNIQUE(resume_id, version)
);
CREATE INDEX IF NOT EXISTS idx_rv_resume ON resume_versions(resume_id, version);
"""


def _now() -> str:
    return datetime.now().isoformat(timespec="seconds")


class ResumeStore:
    def __init__(self, db_path: Path) -> None:
        self.db_path = db_path
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        with self._connection() as conn:
            conn.executescript(SCHEMA)

    @contextmanager
    def _connection(self):
        conn = sqlite3.connect(self.db_path)
        conn.row_factory = sqlite3.Row
        try:
            with conn:
                yield conn
        finally:
            conn.close()

    def create_resume(self, title: str, content: str, target_role: str = "",
                      note: str = "初始版本") -> dict[str, Any]:
        rid = uuid.uuid4().hex[:12]
        now = _now()
        with self._connection() as conn:
            conn.execute(
                "INSERT INTO resumes VALUES (?,?,?,?,?,?)",
                (rid, title.strip() or "未命名简历", target_role.strip(), 1, now, now),
            )
            conn.execute(
                "INSERT INTO resume_versions VALUES (?,?,?,?,?,?)",
                (uuid.uuid4().hex[:12], rid, 1, content, note.strip() or "初始版本", now),
            )
        return self.get_resume(rid)

    def list_resumes(self) -> list[dict[str, Any]]:
        with self._connection() as conn:
            rows = conn.execute(
                "SELECT * FROM resumes ORDER BY updated_at DESC, title"
            ).fetchall()
        return [dict(r) for r in rows]

    def get_resume(self, resume_id: str, include_versions: bool = True) -> dict[str, Any] | None:
        with self._connection() as conn:
            row = conn.execute("SELECT * FROM resumes WHERE id = ?", (resume_id,)).fetchone()
            if not row:
                return None
            result = dict(row)
            if include_versions:
                vs = conn.execute(
                    "SELECT version, content, note, created_at FROM resume_versions "
                    "WHERE resume_id = ? ORDER BY version DESC", (resume_id,)
                ).fetchall()
                result["versions"] = [dict(v) for v in vs]
        return result

    def get_version(self, resume_id: str, version: int) -> dict[str, Any] | None:
        with self._connection() as conn:
            row = conn.execute(
                "SELECT version, content, note, created_at FROM resume_versions "
                "WHERE resume_id = ? AND version = ?", (resume_id, version)
            ).fetchone()
        return dict(row) if row else None

    def save_version(self, resume_id: str, content: str, note: str = "",
                     title: str | None = None, target_role: str | None = None) -> dict[str, Any] | None:
        now = _now()
        with self._connection() as conn:
            row = conn.execute("SELECT * FROM resumes WHERE id = ?", (resume_id,)).fetchone()
            if not row:
                return None
            next_v = int(row["current_version"]) + 1
            conn.execute(
                "INSERT INTO resume_versions VALUES (?,?,?,?,?,?)",
                (uuid.uuid4().hex[:12], resume_id, next_v, content,
                 note.strip() or f"保存为 v{next_v}", now),
            )
            conn.execute(
                "UPDATE resumes SET current_version = ?, title = ?, target_role = ?, updated_at = ? WHERE id = ?",
                (next_v, title.strip() if title is not None else row["title"],
                 target_role.strip() if target_role is not None else row["target_role"], now, resume_id),
            )
        return self.get_resume(resume_id)

    def rollback(self, resume_id: str, version: int, note: str = "") -> dict[str, Any] | None:
        """以历史版本内容生成新版本，不删除任何历史记录。"""
        old = self.get_version(resume_id, version)
        if not old:
            return None
        return self.save_version(
            resume_id, old["content"],
            note=note.strip() or f"回滚自 v{version}",
        )

    def compare(self, resume_id: str, v1: int, v2: int) -> dict[str, Any] | None:
        left = self.get_version(resume_id, v1)
        right = self.get_version(resume_id, v2)
        if not left or not right:
            return None
        a = left["content"].splitlines()
        b = right["content"].splitlines()
        matcher = difflib.SequenceMatcher(None, a, b)
        lines: list[dict[str, str]] = []
        for tag, i1, i2, j1, j2 in matcher.get_opcodes():
            if tag == "equal":
                lines += [{"type": "equal", "text": t} for t in a[i1:i2]]
            if tag in ("replace", "delete"):
                lines += [{"type": "del", "text": t} for t in a[i1:i2]]
            if tag in ("replace", "insert"):
                lines += [{"type": "add", "text": t} for t in b[j1:j2]]
        return {
            "resume_id": resume_id,
            "v1": v1, "v2": v2,
            "lines": lines,
            "added": sum(1 for x in lines if x["type"] == "add"),
            "deleted": sum(1 for x in lines if x["type"] == "del"),
        }

    def delete_resume(self, resume_id: str) -> bool:
        with self._connection() as conn:
            cur = conn.execute("DELETE FROM resumes WHERE id = ?", (resume_id,))
            conn.execute("DELETE FROM resume_versions WHERE resume_id = ?", (resume_id,))
        return cur.rowcount > 0
