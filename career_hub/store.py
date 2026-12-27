"""本地 SQLite 存储，零外部依赖。"""

from __future__ import annotations

import json
import sqlite3
from contextlib import contextmanager
from collections import Counter
from datetime import datetime
from pathlib import Path
from typing import Any

from .models import Post, Snippet

SCHEMA = """
CREATE TABLE IF NOT EXISTS posts (
    fingerprint TEXT PRIMARY KEY,
    note_id TEXT,
    title TEXT,
    content TEXT,
    content_format TEXT DEFAULT 'text',
    url TEXT,
    author TEXT,
    liked_count INTEGER DEFAULT 0,
    source_keyword TEXT,
    publish_time TEXT,
    image_count INTEGER DEFAULT 0,
    images TEXT DEFAULT '[]',
    source_file TEXT,
    content_type TEXT,
    job_tracks TEXT,
    tech_stack TEXT,
    companies TEXT,
    seasons TEXT,
    needs_ocr INTEGER DEFAULT 0,
    quality_flags TEXT,
    updated_at TEXT
);
CREATE TABLE IF NOT EXISTS snippets (
    snippet_id TEXT PRIMARY KEY,
    post_id TEXT,
    post_title TEXT,
    kind TEXT,
    text TEXT,
    tech_stack TEXT,
    metrics TEXT,
    source_url TEXT,
    author TEXT
);
CREATE TABLE IF NOT EXISTS imports (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    source TEXT,
    total INTEGER,
    inserted INTEGER,
    duplicates INTEGER,
    created_at TEXT
);
CREATE TABLE IF NOT EXISTS favorites (
    fingerprint TEXT PRIMARY KEY,
    created_at TEXT
);
CREATE TABLE IF NOT EXISTS post_ocr (
    fingerprint TEXT NOT NULL,
    image_url TEXT NOT NULL,
    text TEXT,
    engine TEXT,
    created_at TEXT,
    PRIMARY KEY (fingerprint, image_url)
);
CREATE TABLE IF NOT EXISTS profile (
    id INTEGER PRIMARY KEY CHECK (id = 1),
    data TEXT NOT NULL,
    updated_at TEXT
);
CREATE INDEX IF NOT EXISTS idx_posts_type ON posts(content_type);
CREATE INDEX IF NOT EXISTS idx_snippets_kind ON snippets(kind);
"""


def _j(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False)


def _lj(value: str | None) -> list[str]:
    return json.loads(value) if value else []


class Store:
    def __init__(self, db_path: Path) -> None:
        self.db_path = db_path
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        with self._connection() as conn:
            conn.executescript(SCHEMA)
            # 兼容旧库：补列而不重建表，避免丢失已有收藏与数据
            cols = {r["name"] for r in conn.execute("PRAGMA table_info(posts)").fetchall()}
            if "images" not in cols:
                conn.execute("ALTER TABLE posts ADD COLUMN images TEXT DEFAULT '[]'")
            if "content_format" not in cols:
                conn.execute("ALTER TABLE posts ADD COLUMN content_format TEXT DEFAULT 'text'")

    @contextmanager
    def _connection(self):
        conn = sqlite3.connect(self.db_path)
        conn.row_factory = sqlite3.Row
        try:
            with conn:
                yield conn
        finally:
            conn.close()

    def save_posts(self, posts: list[Post], snippets_by_post: dict[str, list[Snippet]],
                   source: str = "", total: int = 0, duplicates: int = 0,
                   record_import: bool = True) -> int:
        now = datetime.now().isoformat(timespec="seconds")
        inserted = 0
        with self._connection() as conn:
            for post in posts:
                existed = conn.execute(
                    "SELECT 1 FROM posts WHERE fingerprint = ?", (post.fingerprint,)
                ).fetchone()
                if not existed:
                    inserted += 1
                conn.execute("""
                    INSERT OR REPLACE INTO posts (
                        fingerprint, note_id, title, content, content_format, url, author, liked_count,
                        source_keyword, publish_time, image_count, images, source_file,
                        content_type, job_tracks, tech_stack, companies, seasons,
                        needs_ocr, quality_flags, updated_at
                    ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
                """, (
                    post.fingerprint, post.note_id, post.title, post.content,
                    post.content_format or "text", post.url,
                    post.author, post.liked_count, post.source_keyword, post.publish_time,
                    post.image_count, _j(post.images), post.source_file, post.content_type,
                    _j(post.job_tracks), _j(post.tech_stack), _j(post.companies),
                    _j(post.seasons), int(post.needs_ocr), _j(post.quality_flags), now,
                ))
                conn.execute(
                    "DELETE FROM snippets WHERE post_id IN (?, ?)",
                    (post.fingerprint, post.note_id),
                )
                for sn in snippets_by_post.get(post.fingerprint, []):
                    conn.execute("""
                        INSERT OR REPLACE INTO snippets VALUES (?,?,?,?,?,?,?,?,?)
                    """, (
                        sn.snippet_id, sn.post_id, sn.post_title, sn.kind, sn.text,
                        _j(sn.tech_stack), _j(sn.metrics), sn.source_url, sn.author,
                    ))
            if record_import:
                conn.execute(
                    "INSERT INTO imports (source,total,inserted,duplicates,created_at) VALUES (?,?,?,?,?)",
                    (source, total, inserted, duplicates, now),
                )
        return inserted

    def load_posts(self) -> list[Post]:
        with self._connection() as conn:
            rows = conn.execute("SELECT * FROM posts ORDER BY liked_count DESC, title").fetchall()
        return [Post(
            note_id=r["note_id"] or "", title=r["title"] or "", content=r["content"] or "",
            content_format=(r["content_format"] if "content_format" in r.keys() else None) or "text",
            url=r["url"] or "", author=r["author"] or "", liked_count=r["liked_count"] or 0,
            source_keyword=r["source_keyword"] or "", publish_time=r["publish_time"] or "",
            image_count=r["image_count"] or 0, images=_lj(r["images"] if "images" in r.keys() else None),
            source_file=r["source_file"] or "",
            fingerprint=r["fingerprint"], content_type=r["content_type"] or "其他",
            job_tracks=_lj(r["job_tracks"]), tech_stack=_lj(r["tech_stack"]),
            companies=_lj(r["companies"]), seasons=_lj(r["seasons"]),
            needs_ocr=bool(r["needs_ocr"]), quality_flags=_lj(r["quality_flags"]),
        ) for r in rows]

    def load_snippets(self) -> list[Snippet]:
        with self._connection() as conn:
            rows = conn.execute("SELECT * FROM snippets").fetchall()
        return [Snippet(
            snippet_id=r["snippet_id"], post_id=r["post_id"], post_title=r["post_title"] or "",
            kind=r["kind"] or "", text=r["text"] or "", tech_stack=_lj(r["tech_stack"]),
            metrics=_lj(r["metrics"]), source_url=r["source_url"] or "", author=r["author"] or "",
        ) for r in rows]

    def stats(self) -> dict[str, Any]:
        posts = self.load_posts()
        snippets = self.load_snippets()
        with self._connection() as conn:
            imports = conn.execute(
                "SELECT source,total,inserted,duplicates,created_at FROM imports ORDER BY id DESC LIMIT 20"
            ).fetchall()
        return {
            "posts": len(posts),
            "snippets": len(snippets),
            "content_type": dict(Counter(p.content_type for p in posts)),
            "job_tracks": dict(Counter(t for p in posts for t in p.job_tracks)),
            "tech_stack": dict(Counter(t for p in posts for t in p.tech_stack)),
            "companies": dict(Counter(c for p in posts for c in p.companies)),
            "seasons": dict(Counter(s for p in posts for s in p.seasons)),
            "needs_ocr": sum(1 for p in posts if p.needs_ocr),
            **self.ocr_stats(),
            "recent_imports": [dict(r) for r in imports],
        }

    def favorite(self, fingerprint: str) -> bool:
        """收藏一篇帖子，幂等；返回是否首次收藏。"""
        with self._connection() as conn:
            existed = conn.execute(
                "SELECT 1 FROM favorites WHERE fingerprint = ?", (fingerprint,)
            ).fetchone()
            if existed:
                return False
            conn.execute(
                "INSERT INTO favorites (fingerprint, created_at) VALUES (?, ?)",
                (fingerprint, datetime.now().isoformat(timespec="seconds")),
            )
            return True

    def unfavorite(self, fingerprint: str) -> bool:
        """取消收藏，幂等；返回是否实际删除。"""
        with self._connection() as conn:
            cur = conn.execute("DELETE FROM favorites WHERE fingerprint = ?", (fingerprint,))
            return cur.rowcount > 0

    def favorites(self) -> list[str]:
        with self._connection() as conn:
            rows = conn.execute("SELECT fingerprint FROM favorites ORDER BY created_at DESC").fetchall()
        return [r["fingerprint"] for r in rows]

    # --- 看图摘录（OCR）：按 (帖子指纹, 图片 URL) 幂等保存 ---
    def save_ocr(self, fingerprint: str, image_url: str, text: str, engine: str = "") -> None:
        with self._connection() as conn:
            conn.execute(
                "INSERT OR REPLACE INTO post_ocr (fingerprint, image_url, text, engine, created_at) "
                "VALUES (?, ?, ?, ?, ?)",
                (fingerprint, image_url, text, engine, datetime.now().isoformat(timespec="seconds")),
            )

    def get_ocr(self, fingerprint: str) -> list[dict[str, Any]]:
        """返回某帖已摘录的图片文字，按图片在帖子中的顺序。"""
        with self._connection() as conn:
            post = conn.execute("SELECT images FROM posts WHERE fingerprint = ?", (fingerprint,)).fetchone()
            rows = conn.execute(
                "SELECT image_url, text, engine, created_at FROM post_ocr WHERE fingerprint = ?",
                (fingerprint,),
            ).fetchall()
        order = _lj(post["images"] if post else None)
        index = {u: i for i, u in enumerate(order)}
        items = [dict(r) for r in rows]
        items.sort(key=lambda o: index.get(o["image_url"], 1 << 30))
        return items

    def ocr_stats(self) -> dict[str, int]:
        with self._connection() as conn:
            posts = conn.execute("SELECT COUNT(DISTINCT fingerprint) FROM post_ocr").fetchone()[0]
            images = conn.execute("SELECT COUNT(*) FROM post_ocr").fetchone()[0]
        return {"with_ocr": posts, "ocr_images": images}

    # --- 用户画像：单行 JSON（id 恒为 1），清空帖子库不清画像 ---
    def load_profile(self) -> dict[str, Any]:
        with self._connection() as conn:
            row = conn.execute("SELECT data FROM profile WHERE id = 1").fetchone()
        if not row:
            return {}
        try:
            data = json.loads(row["data"])
        except (json.JSONDecodeError, TypeError):
            return {}
        return data if isinstance(data, dict) else {}

    def save_profile(self, data: dict[str, Any]) -> None:
        with self._connection() as conn:
            conn.execute(
                "INSERT OR REPLACE INTO profile (id, data, updated_at) VALUES (1, ?, ?)",
                (_j(data), datetime.now().isoformat(timespec="seconds")),
            )

    def clear_all(self) -> None:
        with self._connection() as conn:
            conn.executescript(
                "DELETE FROM posts; DELETE FROM snippets; DELETE FROM imports; DELETE FROM favorites;"
                "DELETE FROM post_ocr;"
            )
