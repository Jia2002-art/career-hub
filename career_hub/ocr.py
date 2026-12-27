"""离线看图摘录：对帖子图片做中文 OCR（RapidOCR + ONNXRuntime，CPU 本地运行）。

依赖装在项目内 `.pydeps/`（不动 conda 环境）：
    pip install --no-deps --target .pydeps rapidocr_onnxruntime shapely pyclipper

没有安装依赖时抛 OcrUnavailable，调用方应给用户明确提示，而不是静默失败。
"""

from __future__ import annotations

import hashlib
import time
import sys
import urllib.request
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
PYDEPS = ROOT / ".pydeps"
CACHE_DIR = ROOT / "data" / "ocr_cache"
ENGINE_NAME = "rapidocr_onnxruntime"

HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/126.0 Safari/537.36"
    ),
    "Referer": "https://www.nowcoder.com/",
}

_ENGINE: Any = None


class OcrUnavailable(RuntimeError):
    """本机缺少离线 OCR 依赖。"""


def _load_engine() -> Any:
    global _ENGINE
    if _ENGINE is None:
        if PYDEPS.is_dir() and str(PYDEPS) not in sys.path:
            sys.path.insert(0, str(PYDEPS))
        try:
            from rapidocr_onnxruntime import RapidOCR  # type: ignore
        except Exception as exc:  # pragma: no cover - 环境相关
            raise OcrUnavailable(
                "未安装离线 OCR 依赖：请在项目根执行 "
                "pip install --no-deps --target .pydeps rapidocr_onnxruntime shapely pyclipper"
            ) from exc
        _ENGINE = RapidOCR()
    return _ENGINE


def _cache_path(url: str, cache_dir: Path) -> Path:
    return cache_dir / (hashlib.sha1(url.encode("utf-8")).hexdigest()[:20] + ".img")


def fetch_image(url: str, cache_dir: Path = CACHE_DIR) -> Path:
    """下载图片到本地缓存（同一 URL 只下一次），返回本地路径。"""
    cache_dir.mkdir(parents=True, exist_ok=True)
    path = _cache_path(url, cache_dir)
    if not path.exists() or path.stat().st_size == 0:
        req = urllib.request.Request(url, headers=HEADERS)
        with urllib.request.urlopen(req, timeout=25) as res:
            path.write_bytes(res.read())
    return path


def ocr_image_path(path: Path | str) -> dict[str, Any]:
    """对本地图片做 OCR，返回整段文本与置信度。"""
    engine = _load_engine()
    t0 = time.time()
    try:
        result, _ = engine(str(path))
    except Exception as exc:  # onnxruntime 对损坏图片可能抛各种异常
        raise RuntimeError(f"OCR 失败：{exc}") from exc
    lines: list[str] = []
    scores: list[float] = []
    for row in result or []:
        # RapidOCR 返回 [box, text, score]
        if len(row) >= 3 and str(row[1]).strip():
            lines.append(str(row[1]).strip())
            try:
                scores.append(float(row[2]))
            except (TypeError, ValueError):
                pass
    text = "\n".join(lines)
    avg = round(sum(scores) / len(scores), 3) if scores else 0.0
    return {
        "text": text,
        "lines": len(lines),
        "avg_score": avg,
        "engine": ENGINE_NAME,
        "elapsed": round(time.time() - t0, 2),
    }


def ocr_image_url(url: str, cache_dir: Path = CACHE_DIR) -> dict[str, Any]:
    """下载（带缓存）并识别一张网络图片。"""
    path = fetch_image(url, cache_dir)
    info = ocr_image_path(path)
    info["image_url"] = url
    return info
