"""简历 PDF 导入：提取文字层（PyMuPDF），扫描件回退到离线 OCR。

上传走原始请求体（Content-Type: application/pdf），不依赖 python-multipart。
没有文字层的扫描版 PDF 会渲染前几页为图片再调用 `ocr.py`（RapidOCR，需 .pydeps）。
"""

from __future__ import annotations

import hashlib
import os
import re
import tempfile
import time
from typing import Any, Callable

from .ocr import OcrUnavailable

MAX_BYTES = 15 * 1024 * 1024  # 单文件上限 15 MB
MAX_PAGES = 30                # 文字层最多读取的页数
MIN_TEXT_CHARS = 30           # 去空白后有效字数少于此值视为扫描件，回退 OCR
MAX_OCR_PAGES = 3             # 扫描件 OCR 最多处理前 3 页
MIN_CONTENT_CHARS = 10        # 与手工创建一致的最短正文


class PdfError(ValueError):
    """PDF 无法读取或内容不可用（消息可直接展示给用户）。"""


class PdfUnavailable(RuntimeError):
    """本机缺少 PDF 解析依赖。"""


def _import_fitz() -> Any:
    try:
        import pymupdf as fitz  # type: ignore
        return fitz
    except Exception:
        try:
            import fitz  # type: ignore
            return fitz
        except Exception as exc:  # pragma: no cover - 环境相关
            raise PdfUnavailable(
                "未安装 PDF 解析依赖，请在运行 Web 服务的 Python 环境执行 pip install pymupdf"
            ) from exc


def clean_filename(name: str) -> str:
    """去掉路径与非法字符，保留用于展示的原文件名。"""
    base = re.split(r"[\\/]", (name or "").strip())[-1]
    base = "".join(ch for ch in base if ch >= " " and ch not in '<>:"|?*').strip(" .")
    if not base.lower().endswith(".pdf"):
        base = (base or "resume") + ".pdf"
    return base[:80]


def _clean_text(raw: str) -> str:
    text = raw.replace("\r\n", "\n").replace("\r", "\n")
    text = text.replace("\u3000", " ").replace("\xa0", " ").replace("\ufeff", "")
    out: list[str] = []
    for line in text.split("\n"):
        line = "".join(ch for ch in line if ch == "\t" or ord(ch) >= 32)
        line = re.sub(r"[ \t]+", " ", line).strip()
        if not line:
            if out and out[-1]:
                out.append("")  # 连续空行折叠为一个
            continue
        out.append(line)
    while out and not out[-1]:
        out.pop()
    return "\n".join(out)


def _effective_len(text: str) -> int:
    return len(re.sub(r"\s", "", text))


def _ocr_png_bytes(png: bytes) -> str:
    """默认 OCR：写临时 PNG 交给既有离线 OCR（RapidOCR 读路径最稳）。"""
    from .ocr import ocr_image_path

    with tempfile.NamedTemporaryFile(suffix=".png", delete=False) as fh:
        fh.write(png)
        tmp_path = fh.name
    try:
        return str(ocr_image_path(tmp_path).get("text", ""))
    finally:
        try:
            os.unlink(tmp_path)
        except OSError:
            pass


def extract_pdf(data: bytes, filename: str = "",
                ocr_func: Callable[[bytes], str] | None = None) -> dict[str, Any]:
    """从 PDF 字节提取正文。返回 text/pages/chars/ocr_used/sha256/size/filename 等。

    ocr_func 仅供测试替换：接收页面 PNG 字节，返回识别文字。
    """
    t0 = time.time()
    if not data:
        raise PdfError("上传的文件是空的")
    if len(data) > MAX_BYTES:
        raise PdfError(f"PDF 超过 {MAX_BYTES // (1024 * 1024)} MB 上限")
    if b"%PDF-" not in data[:1024]:
        raise PdfError("不是有效的 PDF 文件（缺少 %PDF- 文件头）")

    fitz = _import_fitz()
    try:
        doc = fitz.open(stream=data, filetype="pdf")
    except Exception as exc:
        raise PdfError(f"PDF 文件损坏或无法打开：{exc}") from exc
    try:
        try:
            if doc.needs_pass:
                raise PdfError("PDF 已加密，请先解除密码后再上传")
        except AttributeError:  # pragma: no cover - 旧版 fitz
            pass
        pages = int(doc.page_count)
        if pages <= 0:
            raise PdfError("PDF 中没有页面")

        chunks: list[str] = []
        for i in range(min(pages, MAX_PAGES)):
            try:
                raw = doc.load_page(i).get_text("text", sort=True)
            except Exception:
                raw = ""
            cleaned = _clean_text(raw or "")
            if cleaned:
                chunks.append(cleaned)
        text = "\n\n".join(chunks)
        ocr_used = False
        ocr_pages = 0

        if _effective_len(text) < MIN_TEXT_CHARS:
            # 扫描件（无文字层）：渲染前几页做离线 OCR
            ocr_used = True
            render_n = min(pages, MAX_OCR_PAGES)
            fn = ocr_func or _ocr_png_bytes
            ocr_chunks: list[str] = []
            for i in range(render_n):
                try:
                    pix = doc.load_page(i).get_pixmap(dpi=150)
                    png = pix.tobytes("png")
                    recognized = _clean_text(fn(png) or "")
                except OcrUnavailable as exc:
                    raise PdfError(
                        "这份 PDF 没有文字层（扫描件），本机缺少离线 OCR 依赖，无法识别文字。"
                        + str(exc)
                    ) from exc
                except PdfError:
                    raise
                except Exception as exc:
                    raise PdfError(f"扫描件 PDF 的 OCR 识别失败：{exc}") from exc
                if recognized:
                    ocr_chunks.append(recognized)
                    ocr_pages += 1
            text = "\n\n".join(ocr_chunks)
            if _effective_len(text) < MIN_CONTENT_CHARS:
                raise PdfError(
                    "未能从这份 PDF 中识别出可用文字，请确认它是文字版简历，或换一份文字清晰的文件"
                )
    finally:
        doc.close()

    return {
        "text": text,
        "pages": pages,
        "chars": _effective_len(text),
        "ocr_used": ocr_used,
        "ocr_pages": ocr_pages,
        "sha256": hashlib.sha256(data).hexdigest(),
        "size": len(data),
        "filename": clean_filename(filename),
        "elapsed": round(time.time() - t0, 2),
    }
