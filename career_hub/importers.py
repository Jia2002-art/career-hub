"""可插拔导入层：把公开帖子文本转换为统一 Post 结构。

支持来源：
- JSON：MediaCrawler / 面经猎手导出格式、通用 JSON
- CSV：任意含 title/content 列的表格
- Markdown / TXT：浏览器手工复制或收藏整理出的文本
- HTML：面经猎手生成的离线备考手册
"""

from __future__ import annotations

import csv
import hashlib
import html.parser
import io
import json
import re
from pathlib import Path
from typing import Any, Iterable

from .models import Post

FIELD_ALIASES: dict[str, tuple[str, ...]] = {
    "note_id": ("note_id", "id", "noteId", "aweme_id", "post_id"),
    "title": ("title", "name", "desc_title", "subject"),
    "content": ("content", "desc", "body", "text", "raw_text", "note_content", "description"),
    "url": ("url", "note_url", "link", "source_url", "href"),
    "author": ("author", "user_nickname", "nickname", "user_name"),
    "liked_count": ("liked_count", "likes", "digg_count", "like_count", "点赞"),
    "source_keyword": ("source_keyword", "keyword", "query", "关键词"),
    "publish_time": ("publish_time", "time", "create_time", "date", "发布时间"),
    "image_count": ("image_count", "img_count", "图片数"),
}


def _pick(data: dict[str, Any], field: str) -> Any:
    lower_map = {str(k).lower(): v for k, v in data.items()}
    for alias in FIELD_ALIASES[field]:
        if alias in data and data[alias] not in (None, ""):
            return data[alias]
        if alias.lower() in lower_map and lower_map[alias.lower()] not in (None, ""):
            return lower_map[alias.lower()]
    return None


def _parse_likes(value: Any) -> int:
    if value is None or value == "":
        return 0
    if isinstance(value, (int, float)):
        return int(value)
    s = str(value).strip().replace(",", "")
    m = re.search(r"(\d+(?:\.\d+)?)\s*(万|w|k|千)?", s, flags=re.IGNORECASE)
    if not m:
        return 0
    num = float(m.group(1))
    unit = (m.group(2) or "").lower()
    if unit in ("万", "w"):
        num *= 10000
    elif unit in ("k", "千"):
        num *= 1000
    return int(num)


def _normalize(text: str) -> str:
    return re.sub(r"[\s\W_]+", "", (text or "").lower())


def make_fingerprint(post: Post) -> str:
    if post.note_id:
        return "id:" + str(post.note_id).strip()
    basis = _normalize(post.title) + "|" + _normalize(post.content)[:800]
    return "hash:" + hashlib.sha1(basis.encode("utf-8")).hexdigest()[:16]


def _normalize_image_urls(value: Any) -> list[str]:
    if isinstance(value, str):
        value = [value]
    if not isinstance(value, list):
        return []
    out: list[str] = []
    for item in value:
        url = item if isinstance(item, str) else (
            item.get("src") or item.get("url") or item.get("imageUrl") if isinstance(item, dict) else None
        )
        if isinstance(url, str) and url.startswith(("http://", "https://")) and url not in out:
            out.append(url)
    return out


def post_from_dict(data: dict[str, Any], source_file: str = "") -> Post | None:
    title = str(_pick(data, "title") or "").strip()
    content = str(_pick(data, "content") or "").strip()
    if not title and not content:
        return None

    images = _normalize_image_urls(
        data.get("images") or data.get("image_list") or data.get("contentImageUrls") or data.get("imageUrls")
    )
    if not images and isinstance(content, str):
        images = _normalize_image_urls(re.findall(r"""<img\b[^>]*?\bsrc\s*=\s*["']([^"']+)["']""", content, re.I))
    img_count = _pick(data, "image_count")
    if img_count is None:
        img_count = len(images)
    try:
        img_count = int(img_count)
    except (TypeError, ValueError):
        img_count = 0

    post = Post(
        note_id=str(_pick(data, "note_id") or "").strip(),
        title=title or content[:40],
        content=content,
        url=str(_pick(data, "url") or "").strip(),
        author=str(_pick(data, "author") or "").strip(),
        liked_count=_parse_likes(_pick(data, "liked_count")),
        source_keyword=str(_pick(data, "source_keyword") or "").strip(),
        publish_time=str(_pick(data, "publish_time") or "").strip(),
        image_count=max(int(img_count), len(images)),
        images=images,
        source_file=source_file,
    )
    post.fingerprint = make_fingerprint(post)
    return post


def _extract_meta_from_text(body: str, post: Post) -> None:
    """从手抄文本里补抓链接与点赞等元信息。"""
    m = re.search(r"https?://[^\s，,）)]+", body)
    if m and not post.url:
        post.url = m.group(0).rstrip("。.,")
    m = re.search(r"(?:点赞|赞数|likes)[：:]\s*(\d+(?:\.\d+)?\s*[万wkK]?)", body, flags=re.IGNORECASE)
    if m and not post.liked_count:
        post.liked_count = _parse_likes(m.group(1))
    urls = _normalize_image_urls(re.findall(r"!\[[^\]]*\]\((https?://[^)\s]+)\)", body))
    if urls:
        post.images = list(dict.fromkeys([*post.images, *urls]))
        post.image_count = max(post.image_count, len(post.images))


def _split_documents(text: str, sep: str) -> list[str]:
    if re.search(sep, text, flags=re.MULTILINE):
        return [part.strip() for part in re.split(sep, text, flags=re.MULTILINE) if part.strip()]
    return [text.strip()] if text.strip() else []


def import_json(path: Path) -> list[Post]:
    raw = json.loads(path.read_text(encoding="utf-8-sig"))
    if isinstance(raw, dict):
        for key in ("data", "items", "notes", "posts", "results"):
            if isinstance(raw.get(key), list):
                raw = raw[key]
                break
        else:
            raw = [raw]
    if not isinstance(raw, list):
        return []
    return [p for item in raw if isinstance(item, dict) if (p := post_from_dict(item, path.name))]


def import_csv(path: Path) -> list[Post]:
    text = path.read_text(encoding="utf-8-sig")
    reader = csv.DictReader(io.StringIO(text))
    return [p for row in reader if (p := post_from_dict(dict(row), path.name))]


def import_markdown(path: Path) -> list[Post]:
    """先按 --- 分大块，再按 ## 分篇；忽略文档总标题与空段。"""
    text = path.read_text(encoding="utf-8-sig")
    posts: list[Post] = []
    for block in re.split(r"^---\s*$", text, flags=re.MULTILINE):
        lines = block.strip().splitlines()
        while lines and (not lines[0].strip() or lines[0].startswith("# ")):
            lines.pop(0)
        if not lines:
            continue
        for part in re.split(r"(?=^##\s+)", "\n".join(lines), flags=re.MULTILINE):
            part = part.strip()
            if not part:
                continue
            plines = part.splitlines()
            first = plines[0].strip()
            title = (first[3:] if first.startswith("## ") else first.lstrip("#")).strip()[:80]
            body = "\n".join(plines[1:]).strip()
            post = Post(title=title, content=body, content_format="markdown", source_file=path.name)
            _extract_meta_from_text(body, post)
            post.fingerprint = make_fingerprint(post)
            posts.append(post)
    return [p for p in posts if p.title or p.content]


def import_txt(path: Path) -> list[Post]:
    text = path.read_text(encoding="utf-8-sig")
    docs = _split_documents(text, r"^={5,}\s*$|^---\s*$")
    posts: list[Post] = []
    for doc in docs:
        lines = [ln.strip() for ln in doc.splitlines() if ln.strip()]
        if not lines:
            continue
        title = lines[0][:80]
        body = "\n".join(lines[1:]) if len(lines) > 1 else ""
        post = Post(title=title, content=body, source_file=path.name)
        _extract_meta_from_text(body, post)
        post.fingerprint = make_fingerprint(post)
        posts.append(post)
    return posts


class _ManualHTMLParser(html.parser.HTMLParser):
    """从离线 HTML 手册中抽取标题与正文段落。"""

    def __init__(self) -> None:
        super().__init__()
        self.sections: list[tuple[str, list[str]]] = []
        self._current_title = ""
        self._current_lines: list[str] = []
        self._tag = ""
        self._buffer: list[str] = []
        self.images: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        self._tag = tag
        if tag == "img":
            src = next((v for k, v in attrs if k == "src" and v), "")
            if src.startswith(("http://", "https://")) and src not in self.images:
                self.images.append(src)
        if tag in ("h1", "h2", "h3", "p", "li"):
            self._buffer = []

    def handle_data(self, data: str) -> None:
        if self._tag in ("h1", "h2", "h3", "p", "li"):
            self._buffer.append(data)

    def handle_endtag(self, tag: str) -> None:
        if tag in ("h1", "h2", "h3", "p", "li"):
            text = re.sub(r"\s+", " ", "".join(self._buffer)).strip()
            self._buffer = []
            if not text:
                return
            if tag in ("h1", "h2", "h3"):
                if self._current_title or self._current_lines:
                    self.sections.append((self._current_title, self._current_lines))
                self._current_title = text
                self._current_lines = []
            else:
                self._current_lines.append(text)
        self._tag = ""

    def finish(self) -> list[tuple[str, list[str]]]:
        if self._current_title or self._current_lines:
            self.sections.append((self._current_title, self._current_lines))
        return self.sections


def import_html(path: Path) -> list[Post]:
    parser = _ManualHTMLParser()
    parser.feed(path.read_text(encoding="utf-8-sig", errors="replace"))
    posts: list[Post] = []
    for title, lines in parser.finish():
        body = "\n".join(lines)
        post = Post(title=title, content=body, source_file=path.name)
        if parser.images:
            post.images = list(parser.images)
            post.image_count = max(post.image_count, len(parser.images))
        _extract_meta_from_text(body, post)
        post.fingerprint = make_fingerprint(post)
        if post.title or post.content:
            posts.append(post)
    return posts


IMPORT_BY_SUFFIX = {
    ".json": import_json,
    ".csv": import_csv,
    ".md": import_markdown,
    ".markdown": import_markdown,
    ".txt": import_txt,
    ".html": import_html,
    ".htm": import_html,
}


def import_path(path: Path) -> list[Post]:
    if not path.exists():
        raise FileNotFoundError(path)
    if path.is_dir():
        posts: list[Post] = []
        for child in sorted(path.rglob("*")):
            if child.is_file() and child.suffix.lower() in IMPORT_BY_SUFFIX:
                posts.extend(import_path(child))
        return posts
    importer = IMPORT_BY_SUFFIX.get(path.suffix.lower())
    if importer is None:
        return []
    return importer(path)


def dedupe(posts: Iterable[Post]) -> tuple[list[Post], int]:
    """按 note_id / 内容指纹去重；保留内容更丰富的一条。"""
    seen: dict[str, Post] = {}
    removed = 0
    for post in posts:
        key = post.fingerprint
        previous = seen.get(key)
        if previous is None:
            seen[key] = post
        else:
            removed += 1
            if len(post.content) > len(previous.content):
                seen[key] = post
    return list(seen.values()), removed
