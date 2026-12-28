"""简历与版本管理（SQLite + 本地 PDF 原件存储）。

设计原则：
- 版本只增不改，回滚也生成新版本，保证历史可审计、可对比；
- 每份简历保存当前版本号，编辑即新增一版，不覆盖旧内容；
- 从 PDF 上传的版本把原件落盘到 data/resume_files/，正文保存提取出的文字；
  写工具只落一份原件，删除简历时一并清理。
"""

from __future__ import annotations

import difflib
import hashlib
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
    source TEXT DEFAULT 'text',
    file_name TEXT DEFAULT '',
    file_path TEXT DEFAULT '',
    file_size INTEGER DEFAULT 0,
    file_pages INTEGER DEFAULT 0,
    file_sha256 TEXT DEFAULT '',
    ocr_used INTEGER DEFAULT 0,
    UNIQUE(resume_id, version)
);
CREATE INDEX IF NOT EXISTS idx_rv_resume ON resume_versions(resume_id, version);
"""

# 旧库迁移：resume_versions 缺少的列（ALTER TABLE ADD COLUMN 保留既有数据）
VERSION_MIGRATIONS = (
    ("source", "TEXT DEFAULT 'text'"),
    ("file_name", "TEXT DEFAULT ''"),
    ("file_path", "TEXT DEFAULT ''"),
    ("file_size", "INTEGER DEFAULT 0"),
    ("file_pages", "INTEGER DEFAULT 0"),
    ("file_sha256", "TEXT DEFAULT ''"),
    ("ocr_used", "INTEGER DEFAULT 0"),
)

# 对外展示的版本列（file_path 是磁盘内部文件名，不外泄）
VERSION_PUBLIC_SQL = (
    "version, content, note, created_at, source, file_name, file_size, file_pages, ocr_used"
)
EMPTY_FILE_COLS: dict[str, Any] = {
    "source": "text", "file_name": "", "file_path": "", "file_size": 0,
    "file_pages": 0, "file_sha256": "", "ocr_used": 0,
}


def _now() -> str:
    return datetime.now().isoformat(timespec="seconds")


class ResumeStore:
    def __init__(self, db_path: Path, files_dir: Path | None = None) -> None:
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        # PDF 原件与数据库同目录（data/resume_files），测试用临时目录天然隔离
        self.files_dir = Path(files_dir) if files_dir else self.db_path.parent / "resume_files"
        with self._connection() as conn:
            conn.executescript(SCHEMA)
            self._migrate(conn)

    @contextmanager
    def _connection(self):
        conn = sqlite3.connect(self.db_path)
        conn.row_factory = sqlite3.Row
        try:
            with conn:
                yield conn
        finally:
            conn.close()

    @staticmethod
    def _migrate(conn: sqlite3.Connection) -> None:
        cols = {r["name"] for r in conn.execute("PRAGMA table_info(resume_versions)")}
        for name, ddl in VERSION_MIGRATIONS:
            if name not in cols:
                conn.execute(f"ALTER TABLE resume_versions ADD COLUMN {name} {ddl}")

    # --- 原件文件 ---

    def _safe_path(self, rel: str) -> Path | None:
        """把库里的相对文件名解析到 files_dir 内，拒绝越界路径。"""
        if not rel:
            return None
        try:
            base = self.files_dir.resolve()
            path = (self.files_dir / rel).resolve()
            path.relative_to(base)
        except (OSError, ValueError):
            return None
        return path

    def _write_file(self, resume_id: str, version: int, pdf: dict[str, Any]) -> dict[str, Any]:
        data: bytes = pdf["data"]
        sha = str(pdf.get("sha256") or hashlib.sha256(data).hexdigest())
        disk_name = f"{resume_id}_v{version}_{sha[:10]}.pdf"
        self.files_dir.mkdir(parents=True, exist_ok=True)
        (self.files_dir / disk_name).write_bytes(data)
        return {
            "source": "pdf",
            "file_name": str(pdf.get("filename") or f"resume_v{version}.pdf"),
            "file_path": disk_name,
            "file_size": int(pdf.get("size") or len(data)),
            "file_pages": int(pdf.get("pages") or 0),
            "file_sha256": sha,
            "ocr_used": 1 if pdf.get("ocr_used") else 0,
        }

    @staticmethod
    def _public_version(row: sqlite3.Row | dict[str, Any]) -> dict[str, Any]:
        d = dict(row)
        file_path = d.pop("file_path", "") or ""
        d["has_file"] = bool(file_path)
        d["source"] = d.get("source") or ("pdf" if file_path else "text")
        d["file_name"] = d.get("file_name") or ""
        d["file_size"] = int(d.get("file_size") or 0)
        d["file_pages"] = int(d.get("file_pages") or 0)
        d["ocr_used"] = bool(d.get("ocr_used"))
        return d

    # --- 简历与版本 ---

    def _insert_version(self, conn: sqlite3.Connection, resume_id: str, version: int,
                        content: str, note: str, now: str,
                        pdf: dict[str, Any] | None) -> None:
        cols = self._write_file(resume_id, version, pdf) if pdf else dict(EMPTY_FILE_COLS)
        conn.execute(
            "INSERT INTO resume_versions (id, resume_id, version, content, note, created_at, "
            "source, file_name, file_path, file_size, file_pages, file_sha256, ocr_used) "
            "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (uuid.uuid4().hex[:12], resume_id, version, content, note, now,
             cols["source"], cols["file_name"], cols["file_path"], cols["file_size"],
             cols["file_pages"], cols["file_sha256"], cols["ocr_used"]),
        )

    def create_resume(self, title: str, content: str, target_role: str = "",
                      note: str = "初始版本", pdf: dict[str, Any] | None = None) -> dict[str, Any]:
        rid = uuid.uuid4().hex[:12]
        now = _now()
        with self._connection() as conn:
            conn.execute(
                "INSERT INTO resumes VALUES (?,?,?,?,?,?)",
                (rid, title.strip() or "未命名简历", target_role.strip(), 1, now, now),
            )
            self._insert_version(
                conn, rid, 1, content,
                note.strip() or ("上传 PDF" if pdf else "初始版本"), now, pdf,
            )
        return self.get_resume(rid)

    def list_resumes(self) -> list[dict[str, Any]]:
        with self._connection() as conn:
            rows = conn.execute(
                "SELECT r.*, (SELECT v.file_name FROM resume_versions v "
                " WHERE v.resume_id = r.id AND v.version = r.current_version) AS current_file_name "
                "FROM resumes r ORDER BY r.updated_at DESC, r.title"
            ).fetchall()
        out = []
        for r in rows:
            d = dict(r)
            d["current_file_name"] = d.get("current_file_name") or ""
            out.append(d)
        return out

    def get_resume(self, resume_id: str, include_versions: bool = True) -> dict[str, Any] | None:
        with self._connection() as conn:
            row = conn.execute("SELECT * FROM resumes WHERE id = ?", (resume_id,)).fetchone()
            if not row:
                return None
            result = dict(row)
            if include_versions:
                vs = conn.execute(
                    f"SELECT {VERSION_PUBLIC_SQL}, file_path FROM resume_versions "
                    "WHERE resume_id = ? ORDER BY version DESC", (resume_id,)
                ).fetchall()
                result["versions"] = [self._public_version(v) for v in vs]
        return result

    def get_version(self, resume_id: str, version: int) -> dict[str, Any] | None:
        with self._connection() as conn:
            row = conn.execute(
                f"SELECT {VERSION_PUBLIC_SQL}, file_path FROM resume_versions "
                "WHERE resume_id = ? AND version = ?", (resume_id, version)
            ).fetchone()
        return self._public_version(row) if row else None

    def version_with_sha(self, resume_id: str, sha256: str) -> int | None:
        """该简历是否已有同内容的 PDF 原件，返回最早关联的版本号。"""
        if not sha256:
            return None
        with self._connection() as conn:
            row = conn.execute(
                "SELECT version FROM resume_versions WHERE resume_id = ? AND file_sha256 = ? "
                "ORDER BY version LIMIT 1", (resume_id, sha256)
            ).fetchone()
        return int(row["version"]) if row else None

    def get_version_file(self, resume_id: str, version: int) -> dict[str, Any] | None:
        """返回某版本的 PDF 原件路径与元信息；无原件或磁盘文件缺失时返回 None。"""
        with self._connection() as conn:
            row = conn.execute(
                "SELECT file_name, file_path, file_size, file_pages, ocr_used FROM resume_versions "
                "WHERE resume_id = ? AND version = ?", (resume_id, version)
            ).fetchone()
        if not row or not row["file_path"]:
            return None
        path = self._safe_path(row["file_path"])
        if not path or not path.is_file():
            return None
        return {
            "path": path,
            "file_name": row["file_name"] or f"resume_v{version}.pdf",
            "file_size": int(row["file_size"] or 0),
            "file_pages": int(row["file_pages"] or 0),
            "ocr_used": bool(row["ocr_used"]),
        }

    def attach_file(self, resume_id: str, version: int, pdf: dict[str, Any]) -> dict[str, Any] | None:
        """为已有版本挂载/更新生成的 PDF 原件（便于站内预览、下载与一键填表自动上传）。"""
        with self._connection() as conn:
            row = conn.execute(
                "SELECT id FROM resume_versions WHERE resume_id = ? AND version = ?",
                (resume_id, version),
            ).fetchone()
            if not row:
                return None
            cols = self._write_file(resume_id, version, pdf)
            conn.execute(
                "UPDATE resume_versions SET source = ?, file_name = ?, file_path = ?, "
                "file_size = ?, file_pages = ?, file_sha256 = ?, ocr_used = ? "
                "WHERE resume_id = ? AND version = ?",
                (
                    cols["source"], cols["file_name"], cols["file_path"],
                    cols["file_size"], cols["file_pages"], cols["file_sha256"],
                    cols["ocr_used"], resume_id, version,
                ),
            )
            conn.execute("UPDATE resumes SET updated_at = ? WHERE id = ?", (_now(), resume_id))
        return self.get_version(resume_id, version)

    def save_version(self, resume_id: str, content: str, note: str = "",
                     title: str | None = None, target_role: str | None = None,
                     pdf: dict[str, Any] | None = None) -> dict[str, Any] | None:
        now = _now()
        with self._connection() as conn:
            row = conn.execute("SELECT * FROM resumes WHERE id = ?", (resume_id,)).fetchone()
            if not row:
                return None
            next_v = int(row["current_version"]) + 1
            self._insert_version(
                conn, resume_id, next_v, content,
                note.strip() or f"保存为 v{next_v}", now, pdf,
            )
            conn.execute(
                "UPDATE resumes SET current_version = ?, title = ?, target_role = ?, updated_at = ? WHERE id = ?",
                (next_v, title.strip() if title is not None else row["title"],
                 target_role.strip() if target_role is not None else row["target_role"], now, resume_id),
            )
        return self.get_resume(resume_id)

    def rollback(self, resume_id: str, version: int, note: str = "") -> dict[str, Any] | None:
        """以历史版本内容生成新版本，不删除任何历史记录；该版有 PDF 原件时一并带过来。"""
        pdf: dict[str, Any] | None = None
        with self._connection() as conn:
            row = conn.execute(
                "SELECT * FROM resume_versions WHERE resume_id = ? AND version = ?",
                (resume_id, version),
            ).fetchone()
            if not row:
                return None
            old = dict(row)
        if old.get("file_path"):
            path = self._safe_path(old["file_path"])
            if path and path.is_file():
                data = path.read_bytes()
                pdf = {
                    "data": data,
                    "filename": old.get("file_name") or f"resume_v{version}.pdf",
                    "sha256": old.get("file_sha256") or hashlib.sha256(data).hexdigest(),
                    "pages": int(old.get("file_pages") or 0),
                    "size": len(data),
                    "ocr_used": bool(old.get("ocr_used")),
                }
        return self.save_version(
            resume_id, old["content"],
            note=note.strip() or f"回滚自 v{version}", pdf=pdf,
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
            rows = conn.execute(
                "SELECT file_path FROM resume_versions WHERE resume_id = ?", (resume_id,)
            ).fetchall()
            cur = conn.execute("DELETE FROM resumes WHERE id = ?", (resume_id,))
            conn.execute("DELETE FROM resume_versions WHERE resume_id = ?", (resume_id,))
        if cur.rowcount > 0:
            for r in rows:
                path = self._safe_path(r["file_path"] or "")
                if path and path.is_file():
                    try:
                        path.unlink()
                    except OSError:
                        pass
        return cur.rowcount > 0
