"""牛客公开面经采集器（匿名接口，无需登录态）。

合规约定：
- 仅访问公开的面经/讨论内容，不触碰登录态、私信或受限内容；
- 默认请求间隔 2.0 秒（下限 0.8 秒），且单轮有总请求预算上限，避免给平台造成压力；
- 遇到 429/403 等限流信号立即停止本轮，不做重试或换 IP 绕过；
- 仅用于个人学习与求职整理，原始数据落盘可溯源，不商业传播。
"""

from __future__ import annotations

import html
import json
import re
import time
import urllib.error
import urllib.request
from datetime import datetime
from pathlib import Path
from typing import Any

from .importers import make_fingerprint
from .models import Post
from .richtext import ensure_images_in_markdown, html_to_markdown, markdown_image_urls

SEARCH_API = "https://gw-c.nowcoder.com/api/sparta/pc/search"
DISCUSS_DETAIL_API = "https://gw-c.nowcoder.com/api/sparta/detail/content-data/detail"
MOMENT_DETAIL_API = "https://gw-c.nowcoder.com/api/sparta/detail/moment-data/detail"
DISCUSS_URL = "https://www.nowcoder.com/discuss"
MOMENT_URL = "https://www.nowcoder.com/feed/main/detail"

USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
)
HEADERS = {
    "User-Agent": USER_AGENT,
    "Content-Type": "application/json; charset=UTF-8",
    "Accept": "application/json, text/plain, */*",
}

DEFAULT_QUERIES = ["后端 面经", "AI应用 面经", "暑期实习 面经"]


class RequestBudgetExceeded(Exception):
    """本轮请求预算耗尽，主动停止，避免持续访问。"""


class PlatformRateLimit(Exception):
    """平台返回限流/拒绝信号，立即停止本轮，不做重试绕过。"""


def html_to_text(raw: str) -> str:
    """将牛客 discussion 的富文本 HTML 转为纯文本，保留段落换行（旧版逻辑，保留兼容）。"""
    if not raw:
        return ""
    text = re.sub(r"<script[^>]*>.*?</script>", "", raw, flags=re.DOTALL | re.IGNORECASE)
    text = re.sub(r"<style[^>]*>.*?</style>", "", text, flags=re.DOTALL | re.IGNORECASE)
    text = re.sub(r"</?(p|div|br|h[1-6]|li|tr)[^>]*>", "\n", text, flags=re.IGNORECASE)
    text = re.sub(r"<[^>]+>", "", text)
    text = html.unescape(text).replace("\xa0", " ")
    text = re.sub(r"[ \t]+", " ", text)
    return re.sub(r"\n\s*\n+", "\n\n", text).strip()


_HTML_TAG_RE = re.compile(r"<[a-zA-Z][^>]*>")


def looks_like_html(value: Any) -> bool:
    return isinstance(value, str) and "<" in value and bool(_HTML_TAG_RE.search(value))


def sync_image_markdown(post: Post) -> None:
    """让正文 Markdown 图片与 images 列表一致：正文引用的图补进列表，列表里缺的图补到文末。"""
    in_md = markdown_image_urls(post.content)
    if not in_md and not post.images:
        return
    ordered: list[str] = []
    for url in [*in_md, *[u.split("#", 1)[0] for u in post.images if u]]:
        if url and url not in ordered:
            ordered.append(url)
    post.content = ensure_images_in_markdown(post.content, ordered)
    post.images = ordered
    post.image_count = max(post.image_count, len(ordered))


def _format_time(value: Any) -> str:
    if value is None or value == "":
        return ""
    if isinstance(value, (int, float)):
        ts = value / 1000 if value > 1e11 else value
        try:
            return datetime.fromtimestamp(ts).strftime("%Y-%m-%d")
        except (OSError, ValueError, OverflowError):
            return ""
    return str(value)[:32]


def _plain_text_field(data: dict[str, Any], key: str) -> str:
    """兼容 newContent.data 富文本数组与纯文本字符串。"""
    value = data.get(key)
    if isinstance(value, str):
        return html_to_text(value) if "<" in value else value.strip()
    if isinstance(value, dict):
        parts = value.get("data") or []
        if isinstance(parts, list):
            return "".join(str(p.get("text", "")) for p in parts if isinstance(p, dict)).strip()
    return ""


def _like_count(data: dict[str, Any]) -> int:
    freq = data.get("frequencyData") or {}
    try:
        return int(freq.get("likeCnt") or 0)
    except (TypeError, ValueError):
        return 0


def _url_from(value: Any) -> str:
    if isinstance(value, str):
        v = value.strip()
        return v if v.startswith(("http://", "https://")) else ""
    if isinstance(value, dict):
        for key in ("src", "url", "imageUrl", "image_url", "link"):
            v = value.get(key)
            if isinstance(v, str) and v.startswith(("http://", "https://")):
                return v
    return ""


IMG_SRC_RE = re.compile(r"""<img\b[^>]*?\bsrc\s*=\s*["']([^"']+)["']""", re.IGNORECASE)


def _extract_images(data: dict[str, Any]) -> list[str]:
    """提取原图直链（去重保序），只存链接不转存文件。"""
    found: list[str] = []
    seen: set[str] = set()

    def add(value: Any) -> None:
        url = _url_from(value)
        if url:
            url = url.split("#", 1)[0]  # 去掉 #pic_center 等展示定位片段
        if url and url not in seen:
            seen.add(url)
            found.append(url)

    img_moment = data.get("imgMoment")
    if isinstance(img_moment, list):
        for item in img_moment:
            add(item)
    elif isinstance(img_moment, dict):
        for key in ("images", "urls", "list"):
            items = img_moment.get(key)
            if isinstance(items, list):
                for item in items:
                    add(item)

    for key in ("contentImageUrls", "images", "image_list", "imageUrls"):
        value = data.get(key)
        if isinstance(value, list):
            for item in value:
                add(item)
        elif isinstance(value, str):
            add(value)

    for key in ("content", "richText", "newContent"):
        value = data.get(key)
        if isinstance(value, str):
            for url in IMG_SRC_RE.findall(value):
                add(html.unescape(url))
        elif isinstance(value, dict):
            for part in value.get("data") or []:
                if not isinstance(part, dict):
                    continue
                for url in IMG_SRC_RE.findall(str(part.get("text", ""))):
                    add(html.unescape(url))
                add(part.get("image") or part.get("url"))
    return found


def _image_count(data: dict[str, Any]) -> int:
    urls = data.get("contentImageUrls")
    if isinstance(urls, list):
        return len(urls)
    img_moment = data.get("imgMoment")
    if isinstance(img_moment, list):
        return len(img_moment)
    if isinstance(img_moment, dict):
        return len(img_moment.get("images") or img_moment.get("urls") or [])
    return 0


def parse_nowcoder_url(url: str) -> tuple[str, str] | None:
    """从原文链接反解 (kind, key)，用于已入库帖子补图而不重跑搜索。"""
    m = re.search(r"/feed/main/detail/([A-Za-z0-9]+)", url or "")
    if m:
        return "moment", m.group(1)
    m = re.search(r"/discuss/(\d+)", url or "")
    if m:
        return "discuss", m.group(1)
    return None


class NowcoderCollector:
    def __init__(self, delay: float = 2.0, timeout: int = 20, max_requests: int = 16) -> None:
        self.delay = max(0.8, float(delay))  # 合规下限，防止高频请求
        self.timeout = timeout
        self.max_requests = max(1, int(max_requests))
        self.request_count = 0
        self._last_request = 0.0

    def _throttle(self) -> None:
        gap = time.monotonic() - self._last_request
        if gap < self.delay:
            time.sleep(self.delay - gap)
        self._last_request = time.monotonic()

    def _request_json(self, url: str, payload: dict[str, Any] | None = None) -> dict[str, Any]:
        if self.request_count >= self.max_requests:
            raise RequestBudgetExceeded(f"本轮已发 {self.request_count} 次请求，达到预算上限")
        self._throttle()
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8") if payload is not None else None
        req = urllib.request.Request(url, data=body, headers=HEADERS, method="POST" if body else "GET")
        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as resp:
                self.request_count += 1
                data = json.load(resp)
            if not isinstance(data, dict) or not data.get("success"):
                code = data.get("code") if isinstance(data, dict) else "unknown"
                if code in (429, 403, 461, 300011) or str(code) in ("429", "403"):
                    raise PlatformRateLimit(f"疑似限流/拒绝，code={code}，停止本轮")
                raise RuntimeError(f"接口返回失败: code={code}")
            return data
        except urllib.error.HTTPError as exc:
            self.request_count += 1
            if exc.code in (403, 429, 503):
                raise PlatformRateLimit(f"HTTP {exc.code}，停止本轮") from exc
            raise RuntimeError(f"请求失败 {url}: HTTP {exc.code}") from exc
        except (urllib.error.URLError, TimeoutError, json.JSONDecodeError) as exc:
            self.request_count += 1
            raise RuntimeError(f"请求失败 {url}: {exc}") from exc

    def search(self, query: str, pages: int = 1, tag_id: int | None = 818) -> list[dict[str, Any]]:
        """按关键词搜索公开面经，返回去重后的候选列表。"""
        results: list[dict[str, Any]] = []
        seen: set[str] = set()
        for page in range(1, max(1, pages) + 1):
            payload: dict[str, Any] = {
                "type": "all",
                "query": query,
                "page": page,
                "order": "create",
                "gioParams": {"searchFrom_var": "顶部导航栏", "searchEnter_var": "主站"},
            }
            if tag_id is not None:
                payload["tag"] = [{"name": "面经", "id": tag_id, "count": None}]
            try:
                data = self._request_json(SEARCH_API, payload)
            except RuntimeError as exc:
                print(f"  [warn] 搜索第 {page} 页失败：{exc}")
                break
            page_data = data.get("data") or {}
            records = page_data.get("records") or []
            if not records:
                break
            for rec in records:
                rc_type = rec.get("rc_type")
                rd = rec.get("data") or {}
                if rc_type == 201:
                    md = rd.get("momentData") or {}
                    uuid = md.get("uuid", "")
                    if uuid and uuid not in seen:
                        seen.add(uuid)
                        results.append({"kind": "moment", "key": uuid, "content_id": rd.get("contentId", ""),
                                        "title": md.get("title", ""), "query": query, "preview": md})
                elif rc_type == 207:
                    cd = rd.get("contentData") or {}
                    cid = str(cd.get("id", ""))
                    if cid and cid not in seen:
                        seen.add(cid)
                        results.append({"kind": "discuss", "key": cid, "content_id": cid,
                                        "title": cd.get("title", ""), "query": query, "preview": cd})
            if page >= int(page_data.get("totalPage") or 1):
                break
        return results

    def fetch_detail(self, item: dict[str, Any]) -> Post | None:
        """拉取候选帖详情，转换为统一 Post。失败时回退到搜索摘要。"""
        kind = item["kind"]
        key = item["key"]
        preview = item.get("preview") or {}
        url = f"{MOMENT_URL}/{key}" if kind == "moment" else f"{DISCUSS_URL}/{key}"
        api = f"{MOMENT_DETAIL_API}/{key}" if kind == "moment" else f"{DISCUSS_DETAIL_API}/{key}"

        detail: dict[str, Any] = {}
        try:
            detail = self._request_json(api).get("data") or {}
        except RuntimeError as exc:
            print(f"  [warn] 详情获取失败（改用搜索摘要）：{exc}")

        src = detail or preview
        title = str(src.get("title") or item.get("title") or "").strip()
        # 富文本 HTML 优先转 Markdown，保留标题 / 表格 / 代码块 / 图片位置；否则回退纯文本
        content, content_format = "", "text"
        raw_html = ""
        for field in ("content", "richText", "newContent"):
            if looks_like_html(src.get(field)):
                raw_html = str(src[field])
                break
        if raw_html:
            content = html_to_markdown(raw_html)
            if content:
                content_format = "markdown"
        if not content:
            content = _plain_text_field(src, "content") or _plain_text_field(src, "newContent")
            if not content and src.get("richText"):
                content = html_to_text(str(src["richText"]))
            if not content and isinstance(preview.get("content"), str):
                content = html_to_text(preview["content"])

        images = _extract_images(src)
        if not images and src is preview:
            images = _extract_images(detail)
        user = src.get("userBrief") or {}
        post = Post(
            note_id=f"nc:{kind}:{key}",
            title=title,
            content=content,
            content_format=content_format,
            url=url,
            author=str(user.get("nickname") or ""),
            liked_count=_like_count(src),
            source_keyword=item.get("query", ""),
            publish_time=_format_time(src.get("createdAt") or src.get("createTime") or src.get("showTime")),
            image_count=max(_image_count(src), len(images)),
            images=images,
            source_file="nowcoder",
        )
        sync_image_markdown(post)
        post.fingerprint = make_fingerprint(post)
        if not detail:
            post.quality_flags.append("详情接口失败，仅含搜索摘要")
        elif not content:
            post.quality_flags.append("详情正文为空，疑似纯图片帖")
        return post if post.title or post.content else None

    def collect(self, queries: list[str], pages: int = 1, max_details: int = 8,
                existing: set[str] | None = None, tag_id: int | None = 818) -> tuple[list[Post], dict[str, Any]]:
        """搜索 + 增量拉详情。existing 为库中已有 fingerprint，命中即跳过。"""
        existing = existing or set()
        candidates: list[dict[str, Any]] = []
        seen_keys: set[str] = set()
        stopped_reason = ""
        for query in queries:
            try:
                found = self.search(query, pages=pages, tag_id=tag_id)
            except (RequestBudgetExceeded, PlatformRateLimit) as exc:
                stopped_reason = str(exc)
                break
            for item in found:
                if item["key"] in seen_keys:
                    continue
                seen_keys.add(item["key"])
                fingerprint = f"id:nc:{item['kind']}:{item['key']}"
                if fingerprint in existing:
                    continue
                candidates.append(item)

        posts: list[Post] = []
        errors = 0
        for item in candidates[:max_details]:
            try:
                post = self.fetch_detail(item)
                if post:
                    posts.append(post)
            except (RequestBudgetExceeded, PlatformRateLimit) as exc:
                stopped_reason = str(exc)
                break
            except Exception as exc:  # 单篇异常不中断整轮
                errors += 1
                print(f"  [warn] 帖子 {item['key']} 处理失败：{exc}")

        report = {
            "queries": queries,
            "candidates": len(candidates),
            "fetched": len(posts),
            "skipped_existing": len(seen_keys) - len(candidates),
            "errors": errors,
            "requests": self.request_count,
            "stopped_reason": stopped_reason,
            "collected_at": datetime.now().isoformat(timespec="seconds"),
        }
        return posts, report


def save_raw_report(raw_dir: Path, report: dict[str, Any], posts: list[Post]) -> Path:
    """原始产物落盘，便于溯源与重放，避免重复请求平台。"""
    raw_dir.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    path = raw_dir / f"nowcoder_{stamp}.json"
    path.write_text(json.dumps({
        "report": report,
        "posts": [p.to_dict() for p in posts],
    }, ensure_ascii=False, indent=2), encoding="utf-8")
    return path
