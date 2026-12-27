"""收藏表与招聘季归组离线自测。"""

from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from career_hub.classifier import season_group  # noqa: E402
from career_hub.store import Store  # noqa: E402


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


if __name__ == "__main__":
    unittest.main()
