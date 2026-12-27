"""收藏表与招聘季归组离线自测。"""

from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from fastapi.testclient import TestClient  # noqa: E402

from career_hub.classifier import is_promotional_post, season_group  # noqa: E402
from career_hub.models import Post  # noqa: E402
from career_hub.store import Store  # noqa: E402
from career_hub.web_api import create_app  # noqa: E402


class FavoritesAndSeasonTest(unittest.TestCase):
    def test_season_group(self) -> None:
        self.assertEqual(season_group(["暑期实习"]), "实习")
        self.assertEqual(season_group(["日常实习", "转正"]), "实习")
        self.assertEqual(season_group(["秋招", "2026届"]), "秋招")
        self.assertEqual(season_group(["提前批"]), "秋招")
        self.assertEqual(season_group(["春招", "提前批"]), "春招")
        self.assertEqual(season_group(["2026届"]), "未标注")
        self.assertEqual(season_group([]), "未标注")

    def test_favorites_idempotent_and_clear(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            store = Store(Path(tmp) / "posts.db")
            self.assertEqual(store.favorites(), [])
            self.assertTrue(store.favorite("fp1"))
            self.assertFalse(store.favorite("fp1"))
            self.assertTrue(store.favorite("fp2"))
            self.assertEqual(set(store.favorites()), {"fp1", "fp2"})
            self.assertTrue(store.unfavorite("fp1"))
            self.assertFalse(store.unfavorite("fp1"))
            self.assertEqual(store.favorites(), ["fp2"])
            store.clear_all()
            self.assertEqual(store.favorites(), [])

    def test_promotional_posts_are_hidden_from_search_but_kept_in_storage(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            app = create_app(
                db_path=base / "posts.db", resume_db_path=base / "resumes.db",
                export_dir=base / "exports", raw_dir=base / "raw",
            )
            posts = [
                Post(fingerprint="useful", title="Redis 面经", content="面试官问了 Redis 缓存"),
                Post(fingerprint="ad", title="Redis 面经资料",
                     content="评论区扣清单，我把 Redis 面经题库私信发你。"),
                Post(fingerprint="referral", title="某公司内推｜开发岗", content="投递链接见正文"),
                Post(fingerprint="discussion", title="内推靠谱吗？",
                     content="讨论内推流程和官网投递的区别。"),
            ]
            app.state.store.save_posts(posts, {}, record_import=False)
            app.state.store.favorite("ad")
            client = TestClient(app)
            result = client.get("/api/posts", params={"q": "Redis", "limit": 1}).json()
            self.assertEqual(result["total"], 1)
            self.assertEqual([p["fingerprint"] for p in result["items"]], ["useful"])
            self.assertEqual(client.get("/api/posts").json()["total"], 2)
            self.assertEqual(client.get("/api/stats").json()["posts"], 2)
            self.assertEqual(client.get("/api/posts", params={"favorites_only": True}).json()["total"], 0)
            self.assertEqual(client.get("/api/posts/ad").status_code, 200)
            self.assertEqual(len(app.state.store.load_posts()), 4)
            self.assertTrue(is_promotional_post(posts[1]))
            self.assertFalse(is_promotional_post(posts[3]))


if __name__ == "__main__":
    unittest.main()
