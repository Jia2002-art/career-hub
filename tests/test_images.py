"""原图直链提取与持久化自测：python -m unittest discover -s tests -v"""

from __future__ import annotations

import json
import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from career_hub.importers import import_path  # noqa: E402
from career_hub.models import Post  # noqa: E402
from career_hub.nowcoder import (  # noqa: E402
    NowcoderCollector, _extract_images, parse_nowcoder_url,
)
from career_hub.pipeline import run_refresh_images  # noqa: E402
from career_hub.store import Store  # noqa: E402


class ImagesTest(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.base = Path(self.tmp.name)

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_extract_images_from_moment_and_discuss(self) -> None:
        moment = {
            "imgMoment": [
                {"src": "https://uploadfiles.nowcoder.com/a.png", "width": 534, "height": 711},
                {"src": "https://uploadfiles.nowcoder.com/b.png"},
                {"src": "https://uploadfiles.nowcoder.com/a.png"},  # 重复
            ],
            "content": "见图",
        }
        self.assertEqual(_extract_images(moment), [
            "https://uploadfiles.nowcoder.com/a.png",
            "https://uploadfiles.nowcoder.com/b.png",
        ])
        discuss = {
            "content": '<p>面经</p><img src="https://uploadfiles.nowcoder.com/c.jpg" />'
                       '<p><img src="https://uploadfiles.nowcoder.com/d.png"></p>',
            "contentImageUrls": ["https://uploadfiles.nowcoder.com/c.jpg"],
        }
        self.assertEqual(_extract_images(discuss), [
            "https://uploadfiles.nowcoder.com/c.jpg",
            "https://uploadfiles.nowcoder.com/d.png",
        ])

    def test_parse_nowcoder_url(self) -> None:
        self.assertEqual(
            parse_nowcoder_url("https://www.nowcoder.com/feed/main/detail/5fd46cb71a844c8388776948d3bb9f45"),
            ("moment", "5fd46cb71a844c8388776948d3bb9f45"),
        )
        self.assertEqual(
            parse_nowcoder_url("https://www.nowcoder.com/discuss/966035620780871680"),
            ("discuss", "966035620780871680"),
        )
        self.assertIsNone(parse_nowcoder_url("https://example.com/other"))

    def test_store_persists_images_and_migrates_legacy_db(self) -> None:
        db = self.base / "legacy.db"
        conn = sqlite3.connect(db)
        conn.executescript("""
            CREATE TABLE posts (
                fingerprint TEXT PRIMARY KEY, note_id TEXT, title TEXT, content TEXT,
                url TEXT, author TEXT, liked_count INTEGER DEFAULT 0, source_keyword TEXT,
                publish_time TEXT, image_count INTEGER DEFAULT 0, source_file TEXT,
                content_type TEXT, job_tracks TEXT, tech_stack TEXT, companies TEXT,
                seasons TEXT, needs_ocr INTEGER DEFAULT 0, quality_flags TEXT, updated_at TEXT
            );
            INSERT INTO posts (fingerprint,title,image_count) VALUES ('id:nc:moment:abc','旧帖子',3);
        """)
        conn.commit()
        conn.close()

        store = Store(db)
        posts = store.load_posts()
        self.assertEqual(len(posts), 1)
        self.assertEqual(posts[0].images, [])
        self.assertEqual(posts[0].image_count, 3)

        posts[0].images = ["https://uploadfiles.nowcoder.com/x.png"]
        store.save_posts(posts, {}, record_import=False)
        reloaded = store.load_posts()[0]
        self.assertEqual(reloaded.images, ["https://uploadfiles.nowcoder.com/x.png"])
        self.assertEqual(reloaded.image_count, 3)

    def test_importers_extract_image_urls(self) -> None:
        p = self.base / "posts.json"
        p.write_text(json.dumps([{
            "title": "面经", "content": "题目见图",
            "images": [{"src": "https://cdn.example.com/1.png"}, "https://cdn.example.com/2.png"],
        }], ensure_ascii=False), encoding="utf-8")
        posts = import_path(p)
        self.assertEqual(len(posts[0].images), 2)
        self.assertEqual(posts[0].image_count, 2)

    def test_refresh_images_is_low_frequency_and_idempotent(self) -> None:
        store = Store(self.base / "career_hub.db")
        post = Post(
            note_id="nc:moment:abc", title="图片面经", image_count=2,
            url="https://www.nowcoder.com/feed/main/detail/abc",
        )
        post.fingerprint = "id:nc:moment:abc"
        store.save_posts([post], {}, record_import=False)

        fake_resp = {"success": True, "code": 0, "data": {
            "imgMoment": [
                {"src": "https://uploadfiles.nowcoder.com/1.png"},
                {"src": "https://uploadfiles.nowcoder.com/2.png"},
            ]
        }}
        with mock.patch.object(NowcoderCollector, "_request_json", return_value=fake_resp) as m:
            r1 = run_refresh_images(store, delay=2.0, max_requests=8)
        self.assertEqual(r1["updated"], 1)
        self.assertEqual(r1["images"], 2)
        self.assertEqual(len(store.load_posts()[0].images), 2)
        self.assertEqual(m.call_count, 1)

        with mock.patch.object(NowcoderCollector, "_request_json") as m2:
            r2 = run_refresh_images(store, delay=2.0, max_requests=8)
        self.assertEqual(r2["targets"], 0)
        self.assertEqual(m2.call_count, 0)


if __name__ == "__main__":
    unittest.main()
