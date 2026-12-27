"""看图摘录（离线 OCR）自测：python -m unittest tests.test_ocr -v"""

from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from career_hub.models import Post  # noqa: E402
from career_hub.pipeline import run_ocr  # noqa: E402
from career_hub.store import Store  # noqa: E402

IMGS = [
    "https://uploadfiles.nowcoder.com/images/a/AAA",
    "https://uploadfiles.nowcoder.com/images/b/BBB",
    "https://uploadfiles.nowcoder.com/images/c/CCC",
]


def _post(fp: str, images: list[str], content_type: str = "简历") -> Post:
    return Post(
        note_id="note-" + fp, title="帖子 " + fp, content="求点评", url="https://www.nowcoder.com/1",
        image_count=len(images), images=list(images), source_file="test",
        fingerprint=fp, content_type=content_type,
    )


class OcrStoreTest(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.store = Store(Path(self.tmp.name) / "t.db")

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_save_and_order_by_post_images(self) -> None:
        self.store.save_posts([_post("fp1", IMGS)], {}, record_import=False)
        self.store.save_ocr("fp1", IMGS[2], "第三张的文字", "fake")
        self.store.save_ocr("fp1", IMGS[0], "第一张的文字", "fake")
        items = self.store.get_ocr("fp1")
        self.assertEqual([i["image_url"] for i in items], [IMGS[0], IMGS[2]])
        self.assertEqual(items[0]["text"], "第一张的文字")

        # 同一 (帖子, 图片) 再存是覆盖而非追加
        self.store.save_ocr("fp1", IMGS[0], "第一张（修正版）", "fake")
        items = self.store.get_ocr("fp1")
        self.assertEqual(len(items), 2)
        self.assertEqual(items[0]["text"], "第一张（修正版）")

        st = self.store.ocr_stats()
        self.assertEqual(st, {"with_ocr": 1, "ocr_images": 2})
        self.assertEqual(self.store.stats()["with_ocr"], 1)

    def test_clear_all_removes_ocr(self) -> None:
        self.store.save_posts([_post("fp1", IMGS)], {}, record_import=False)
        self.store.save_ocr("fp1", IMGS[0], "x", "fake")
        self.store.clear_all()
        self.assertEqual(self.store.get_ocr("fp1"), [])


class RunOcrTest(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.store = Store(Path(self.tmp.name) / "t.db")
        self.store.save_posts(
            [_post("resume", IMGS[:2], "简历"), _post("exam", IMGS[2:], "面经")], {},
            record_import=False,
        )

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_limit_prefers_resume_and_is_idempotent(self) -> None:
        calls: list[str] = []

        def fake_ocr(url: str, cache_dir=None) -> dict:
            calls.append(url)
            return {"text": "文字:" + url[-3:], "lines": 1, "avg_score": 0.9, "engine": "fake", "elapsed": 0.1}

        with mock.patch("career_hub.ocr.ocr_image_url", side_effect=fake_ocr):
            first = run_ocr(self.store, content_type="", limit=1, max_images=4)
            self.assertEqual(first["posts"], 1)
            self.assertEqual(first["images"], 2)
            self.assertEqual(calls, IMGS[:2])  # 简历 优先于 面经
            self.assertEqual([i["text"] for i in self.store.get_ocr("resume")], ["文字:AAA", "文字:BBB"])

            # 已摘录的图片不会重复识别；继续处理下一条待办（面经帖）
            second = run_ocr(self.store, limit=5, max_images=4)
            self.assertEqual(second["posts"], 1)
            self.assertEqual(calls[-1], IMGS[2])
            self.assertEqual(len(self.store.get_ocr("resume")), 2)

    def test_max_images_caps_per_post(self) -> None:
        with mock.patch("career_hub.ocr.ocr_image_url",
                        return_value={"text": "t", "engine": "fake"}):
            r = run_ocr(self.store, fingerprint="resume", max_images=1)
        self.assertEqual(r["images"], 1)
        self.assertEqual(len(self.store.get_ocr("resume")), 1)

    def test_single_image_failure_does_not_abort(self) -> None:
        def flaky(url: str, cache_dir=None) -> dict:
            if url == IMGS[0]:
                raise RuntimeError("下载超时")
            return {"text": "ok", "engine": "fake"}

        with mock.patch("career_hub.ocr.ocr_image_url", side_effect=flaky):
            r = run_ocr(self.store, fingerprint="resume")
        self.assertEqual(r["failed"], 1)
        self.assertEqual(r["images"], 1)
        self.assertTrue(len(r["errors"]) == 1)

    def test_unavailable_engine_reports_error(self) -> None:
        from career_hub.ocr import OcrUnavailable

        with mock.patch("career_hub.ocr.ocr_image_url", side_effect=OcrUnavailable("缺少依赖")):
            r = run_ocr(self.store, fingerprint="resume")
        self.assertEqual(r["error"], "ocr_unavailable")
        self.assertIn("缺少依赖", r["message"])

    def test_missing_post_or_images(self) -> None:
        self.assertEqual(run_ocr(self.store, fingerprint="nope")["error"], "not_found")
        self.store.save_posts([_post("noimg", [])], {}, record_import=False)
        self.assertEqual(run_ocr(self.store, fingerprint="noimg")["error"], "no_images")


class RealOcrTest(unittest.TestCase):
    """真跑一次离线 OCR：用 Pillow 画一张带中文的图；缺依赖/字体时跳过。"""

    def test_ocr_reads_chinese_text(self) -> None:
        try:
            from PIL import Image, ImageDraw, ImageFont
            from career_hub.ocr import _load_engine
        except Exception:
            self.skipTest("缺少 PIL 或 OCR 依赖")
        font_path = next(
            (p for p in ("C:/Windows/Fonts/msyh.ttc", "C:/Windows/Fonts/simhei.ttf") if Path(p).exists()), None
        )
        if not font_path:
            self.skipTest("没有中文字体")
        try:
            _load_engine()
        except Exception as exc:
            self.skipTest(f"OCR 引擎不可用：{exc}")

        from career_hub.ocr import ocr_image_path
        with tempfile.TemporaryDirectory() as tmp:
            img = Image.new("RGB", (720, 160), "white")
            draw = ImageDraw.Draw(img)
            font = ImageFont.truetype(font_path, 40)
            draw.text((30, 50), "简历项目：订单系统重构", fill="black", font=font)
            p = Path(tmp) / "t.png"
            img.save(p)
            info = ocr_image_path(p)
        self.assertIn("项目", info["text"].replace(" ", ""))
        self.assertGreater(info["lines"], 0)
        self.assertEqual(info["engine"], "rapidocr_onnxruntime")


if __name__ == "__main__":
    unittest.main()
