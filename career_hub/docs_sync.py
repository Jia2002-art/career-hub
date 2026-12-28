"""腾讯文档智能表格自动同步（可选 Playwright，仅调用公开只读数据接口）。

设计要点：
- 不读取用户浏览器的 Cookie / 登录态，也不模拟点击导出按钮；
  用 Playwright 打开分享页，是为了让页面 JS 生成带签名的 `dop-api/get/sheet` 请求，
  再在页面上下文内按行区间拉取公开数据（对访客开放的只读接口）。
- 接口返回的 `smartsheet` 字段是 base64 + zlib 压缩的表格块，本模块零额外依赖解码，
  还原出「字段 ID → 列名」、多选选项与单元格文本/超链接，最后走 `jobs.parse_rows` 的
  统一字段别名与归一化管道。
- Playwright 为可选依赖；未安装时抛 `BrowserSyncUnavailable`，不影响其余功能。
"""

from __future__ import annotations

import base64
import json
import re
import time
import zlib
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from .jobs import ROOT, parse_rows

DEFAULT_PROFILE_DIR = ROOT / "data" / "browser_profile"
DEFAULT_HEAD_BLOCK = (0, 60)
PAGE_CHUNK = 1769  # 与腾讯文档默认 chunkCellSize=15000 对应的单次行数
CN_TZ = timezone(timedelta(hours=8))

EDGE_CANDIDATES = (
    "C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe",
    "C:/Program Files/Microsoft/Edge/Application/msedge.exe",
)


class BrowserSyncUnavailable(RuntimeError):
    """Playwright 或 Edge 不可用时抛出。"""


class DocsSyncError(RuntimeError):
    """同步腾讯文档失败（页面不可访问 / 接口格式变化 / 无数据）。"""


def _iter_dicts(obj: Any):
    if isinstance(obj, dict):
        yield obj
        for value in obj.values():
            yield from _iter_dicts(value)
    elif isinstance(obj, list):
        for value in obj:
            yield from _iter_dicts(value)


def decode_sheet_block(resp: dict[str, Any]) -> list[Any]:
    """把 `dop-api/get/sheet` 响应中的压缩块解成 Python 对象。"""
    if resp.get("retcode") not in (0, None):
        raise DocsSyncError(f"腾讯文档接口返回错误：{resp.get('errmsg') or resp.get('retcode')}")
    text_items = (resp.get("data") or {}).get("initialAttributedText", {}).get("text") or []
    blocks: list[Any] = []
    for item in text_items:
        encoded = item.get("smartsheet") or ""
        if not encoded:
            continue
        try:
            raw = zlib.decompress(base64.b64decode(encoded + "=" * (-len(encoded) % 4)))
            blocks.append(json.loads(raw.decode("utf-8")))
        except (ValueError, zlib.error) as exc:
            raise DocsSyncError("腾讯文档数据块解码失败，接口格式可能已变化") from exc
    return blocks


def extract_fields_and_options(blocks: list[Any]) -> tuple[dict[str, str], dict[str, str]]:
    """从表头块提取「字段 ID → 列名」与「选项 ID → 选项文本」。"""
    fields: dict[str, str] = {}
    options: dict[str, str] = {}
    for chunk in _iter_dicts(blocks):
        k3 = (chunk.get("c") or {}).get("k3")
        defs = k3.get("k3") if isinstance(k3, dict) else None
        if not isinstance(defs, dict):
            continue
        for fid, fdef in defs.items():
            if not isinstance(fdef, dict):
                continue
            name = fdef.get("k30")
            if isinstance(name, str) and name:
                fields[fid] = name
            for opt in ((fdef.get("k9") or {}).get("k3") or []):
                if isinstance(opt, dict) and opt.get("k1"):
                    options[str(opt["k1"])] = str(opt.get("k2") or "")
    return fields, options


def _cell_value(cell: Any, options: dict[str, str]) -> str:
    if not isinstance(cell, dict):
        return ""
    parts = cell.get("k1")
    if isinstance(parts, list):
        text = "".join(str(p.get("k2") or "") for p in parts if isinstance(p, dict))
        if text.strip():
            return text.strip()
    # 日期型单元格（如「更新时间」）：时间戳在 k4（毫秒）
    ts = cell.get("k4")
    if ts not in (None, ""):
        try:
            num = float(ts)
        except (TypeError, ValueError):
            return str(ts)
        if num > 1e11:
            num /= 1000.0
        try:
            return datetime.fromtimestamp(num, CN_TZ).strftime("%Y-%m-%d %H:%M:%S")
        except (OverflowError, OSError, ValueError):
            return str(ts)
    for link in (cell.get("k8") or []):
        if isinstance(link, dict) and (link.get("k3") or link.get("k2")):
            return str(link.get("k3") or link.get("k2"))
    refs = cell.get("k9") or []
    if refs and options:
        return " / ".join(options.get(str(r), str(r)) for r in refs)
    return ""


def extract_rows(blocks: list[Any], fields: dict[str, str],
                 options: dict[str, str]) -> list[dict[str, str]]:
    """从数据块还原按列名索引的职位行。"""
    rows: list[dict[str, str]] = []
    for chunk in _iter_dicts(blocks):
        k2 = (chunk.get("c") or {}).get("k2")
        rowmap = k2.get("k1") if isinstance(k2, dict) else None
        if not isinstance(rowmap, dict):
            continue
        for row_obj in rowmap.values():
            cells = row_obj.get("k1") if isinstance(row_obj, dict) else None
            if not isinstance(cells, dict):
                continue
            row = {fields.get(fid, fid): _cell_value(cell, options)
                   for fid, cell in cells.items()}
            if any(row.values()):
                rows.append(row)
    return rows


def _position_from_row(row: dict[str, str]) -> str:
    """这张表没有独立岗位列，用「整体文案」首行标题或「企业 · 招聘类型」生成岗位摘要。"""
    for key in ("整体文案", "招聘文案", "岗位", "职位", "标题"):
        val = (row.get(key) or "").strip()
        if not val:
            continue
        first = next((line.strip() for line in val.splitlines() if line.strip()), "")
        first = re.sub(r"^#+\s*", "", first)
        first = re.sub(r"[\U0001F300-\U0001FAFF\u2600-\u27BF]", "", first).strip()
        if first and first not in ("招聘推文", "内推招聘（重要）"):
            return first[:80]
    company = (row.get("企业名称") or "").strip()
    kind = (row.get("招聘类型") or row.get("内推分组") or row.get("行业类型") or "").strip()
    if company and kind:
        return f"{company} · {kind}"[:80]
    return company or kind or "校园招聘"


def normalize_docs_rows(rows: list[dict[str, str]],
                        field_map: dict[str, str] | None = None) -> list[dict[str, str]]:
    """补齐岗位列后复用 `jobs.parse_rows` 的字段别名与归一化。"""
    normalized: list[dict[str, str]] = []
    for row in rows:
        enriched = dict(row)
        if not any(k in enriched for k in ("岗位", "职位", "position", "job", "title")):
            enriched["岗位"] = _position_from_row(row)
        if field_map and "position" in field_map:
            enriched["岗位"] = enriched.get(field_map["position"], enriched["岗位"])
        normalized.append(enriched)
    parsed = parse_rows(json.dumps(normalized, ensure_ascii=False), "json", field_map)
    # 过滤掉没有链接也没有内推码的分区提示行（如「必投的重点企业（HC更多）」）
    return [r for r in parsed if r.get("url") or r.get("referral_code")]


def _find_edge() -> str | None:
    return next((p for p in EDGE_CANDIDATES if Path(p).is_file()), None)


def encode_sheet_block(obj: Any) -> str:
    """把 Python 对象编码成腾讯文档响应使用的 base64 + zlib 字符串（供离线测试）。"""
    return base64.b64encode(zlib.compress(json.dumps(obj, ensure_ascii=False).encode("utf-8"))).decode("ascii")


def sync_docs(url: str, *, edge_path: str | None = None,
              profile_dir: Path | None = None, headless: bool = True,
              timeout: float = 45.0,
              field_map: dict[str, str] | None = None) -> list[dict[str, str]]:
    """用 Playwright 拉取腾讯文档智能表格，返回标准职位字段列表。"""
    try:
        from playwright.sync_api import sync_playwright  # type: ignore[import-not-found]
    except ImportError as exc:
        raise BrowserSyncUnavailable("自动同步需要安装 Playwright：pip install playwright") from exc
    exe = edge_path or _find_edge()
    if not exe:
        raise BrowserSyncUnavailable("未找到本机 Edge 浏览器，无法执行自动同步")
    if "docs.qq.com" not in url:
        raise DocsSyncError("目前仅支持 docs.qq.com 的腾讯文档链接")
    profile = Path(profile_dir or DEFAULT_PROFILE_DIR)
    profile.mkdir(parents=True, exist_ok=True)

    capture: list[str] = []
    with sync_playwright() as pw:
        ctx = pw.chromium.launch_persistent_context(
            user_data_dir=str(profile), executable_path=exe, headless=headless,
            args=["--no-first-run", "--disable-gpu"],
            viewport={"width": 1440, "height": 900},
        )
        try:
            page = ctx.pages[0] if ctx.pages else ctx.new_page()
            page.on("request", lambda r: capture.append(r.url) if "dop-api/get/sheet" in r.url else None)
            page.goto(url, wait_until="domcontentloaded", timeout=int(timeout * 1000))
            deadline = time.monotonic() + timeout
            while not capture and time.monotonic() < deadline:
                page.wait_for_timeout(300)
            if not capture:
                raise DocsSyncError("未捕获到表格数据接口，请确认链接可公开访问或页面结构未变化")
            page.wait_for_timeout(1200)
            base_url = capture[-1]

            def _rewrite(start: int, end: int) -> str:
                u = re.sub(r"startrow=\d+", f"startrow={start}", base_url)
                return re.sub(r"endrow=\d+", f"endrow={end}", u)

            def _fetch(u: str) -> dict[str, Any]:
                text = page.evaluate(
                    "async (url) => { const r = await fetch(url, {credentials: 'include'}); return await r.text(); }",
                    u,
                )
                return json.loads(text)

            head_resp = _fetch(_rewrite(*DEFAULT_HEAD_BLOCK))
            data_resp = _fetch(base_url)
            max_row = int((data_resp.get("data") or {}).get("maxrow") or 0)
            responses = [head_resp, data_resp]
            # 大表按区间补齐剩余行（签名参数沿用页面生成的值）
            start = int((data_resp.get("data") or {}).get("endrow") or 0) + 1
            while max_row and start < max_row:
                responses.append(_fetch(_rewrite(start, min(start + PAGE_CHUNK - 1, max_row - 1))))
                start += PAGE_CHUNK
        finally:
            ctx.close()

    blocks: list[Any] = []
    for resp in responses:
        blocks.extend(decode_sheet_block(resp))
    fields, options = extract_fields_and_options(blocks)
    if not fields:
        raise DocsSyncError("未解析出表头字段，接口格式可能已变化")
    return normalize_docs_rows(extract_rows(blocks, fields, options), field_map)
