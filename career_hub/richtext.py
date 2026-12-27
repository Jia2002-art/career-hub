"""富文本（HTML）与 Markdown 互转，以及 Markdown 的安全渲染。

用途：
- 牛客 discussion 的正文是富文本 HTML（含标题、表格、图片、代码块），
  入库前用 ``html_to_markdown`` 转成 Markdown，保留结构，不再拍平成纯文本；
- 详情页用 ``markdown_to_html`` 渲染成可展示的 HTML（markdown + bleach 清洗）；
- 列表预览 / 分类统计用 ``strip_markdown`` 去掉语法标记。

本模块只做字符串处理，不发网络请求、不写库，便于单元测试。
"""

from __future__ import annotations

import re
import urllib.parse
from typing import Any, Iterable

import bleach
import markdown as _markdown
from bs4 import BeautifulSoup, Comment, NavigableString, Tag

__all__ = [
    "html_to_markdown",
    "strip_markdown",
    "markdown_to_html",
    "markdown_image_urls",
    "ensure_images_in_markdown",
]

_SKIP_TAGS = {"script", "style", "noscript", "iframe", "svg", "canvas", "template", "form", "input", "button"}

# 白名单：与 Markdown 渲染可能产出的标签一一对应；表格外层另包滚动容器
_ALLOWED_TAGS = [
    "h1", "h2", "h3", "h4", "h5", "h6",
    "p", "br", "hr", "blockquote",
    "ul", "ol", "li",
    "strong", "em", "del", "code", "pre",
    "table", "thead", "tbody", "tr", "th", "td",
    "a", "img", "sup", "sub",
]
_ALLOWED_ATTRS = {
    "a": ["href", "title"],
    "img": ["src", "alt", "title"],
    "code": ["class"],
    "th": ["align"],
    "td": ["align"],
}
_ALLOWED_PROTOCOLS = ["http", "https", "mailto"]

_MD_EXTENSIONS = ["tables", "fenced_code", "nl2br", "sane_lists"]


def _md_renderer() -> "_markdown.Markdown":
    # 每次新建实例：Markdown 实例内部带状态，线程/并发下不复用
    return _markdown.Markdown(extensions=_MD_EXTENSIONS, output_format="html")


# --------------------------------------------------------------------------- #
# HTML -> Markdown
# --------------------------------------------------------------------------- #

def _norm_inline_text(text: str) -> str:
    return re.sub(r"\s+", " ", text)


def _alt(node: Tag) -> str:
    alt = _norm_inline_text(str(node.get("alt") or "")).strip()
    return alt.replace("[", "(").replace("]", ")") if alt else "图片"


def _clean_img_src(raw: Any) -> str:
    src = str(raw or "").strip()
    if not src:
        return ""
    # 牛客图片常带 #pic_center 之类的定位片段，去掉避免同一图片多个 URL
    src = src.split("#", 1)[0]
    if src.startswith("//"):
        src = "https:" + src
    if not src.startswith(("http://", "https://")):
        return ""
    return src


def _clean_href(raw: Any) -> str:
    href = str(raw or "").strip()
    if not href:
        return ""
    # 牛客外链走跳转接口：/api/sparta/jump/link?link=<encoded>
    if "jump/link" in href and "link=" in href:
        try:
            query = urllib.parse.parse_qs(urllib.parse.urlparse(href).query)
            target = (query.get("link") or [""])[0]
            if target.startswith(("http://", "https://")):
                href = target
        except ValueError:
            pass
    if href.startswith("//"):
        href = "https:" + href
    if href.startswith(("http://", "https://", "mailto:")):
        return href
    return ""


def _code_span(text: str) -> str:
    if not text:
        return ""
    ticks = "`"
    while ticks in text:
        ticks += "`"
    pad = " " if text.startswith("`") or text.endswith("`") else ""
    return f"{ticks}{pad}{text}{pad}{ticks}"


def _inline_children(children: Iterable[Any]) -> str:
    parts: list[str] = []
    for child in children:
        if isinstance(child, Comment):
            continue
        if isinstance(child, NavigableString):
            parts.append(_norm_inline_text(str(child)))
            continue
        if not isinstance(child, Tag):
            continue
        name = child.name.lower()
        if name in _SKIP_TAGS:
            continue
        if name == "br":
            parts.append("\n")
            continue
        if name == "img":
            src = _clean_img_src(child.get("src"))
            if src:
                parts.append(f"![{_alt(child)}]({src})")
            continue
        if name in ("strong", "b"):
            inner = _inline_children(child.children).strip()
            if inner:
                parts.append(f"**{inner}**")
            continue
        if name in ("em", "i"):
            inner = _inline_children(child.children).strip()
            if inner:
                parts.append(f"*{inner}*")
            continue
        if name in ("del", "s", "strike"):
            inner = _inline_children(child.children).strip()
            if inner:
                parts.append(f"~~{inner}~~")
            continue
        if name == "code":
            parts.append(_code_span(child.get_text()))
            continue
        if name == "a":
            inner = _inline_children(child.children).strip()
            href = _clean_href(child.get("href"))
            if not inner:
                continue
            if href and inner != href:
                parts.append(f"[{inner}]({href})")
            else:
                parts.append(inner)
            continue
        # span / sup / sub / u / mark / font 等行内标签：只保留内容
        parts.append(_inline_children(child.children))
    return "".join(parts)


def _inline(node: Tag) -> str:
    return _inline_children(node.children)


def _list_to_md(node: Tag, depth: int = 0) -> str:
    ordered = node.name.lower() == "ol"
    number = 1
    if ordered:
        try:
            number = int(str(node.get("start") or "1").strip())
        except ValueError:
            number = 1
    lines: list[str] = []
    indent = "    " * depth
    for li in node.find_all("li", recursive=False):
        inline_children: list[Any] = []
        nested: list[Tag] = []
        for child in li.children:
            if isinstance(child, Tag) and child.name and child.name.lower() in ("ul", "ol"):
                nested.append(child)
            else:
                inline_children.append(child)
        text = _norm_inline_text(_inline_children(inline_children)).strip()
        marker = f"{number}. " if ordered else "- "
        if text:
            lines.append(f"{indent}{marker}{text}")
        number += 1
        for sub in nested:
            sub_md = _list_to_md(sub, depth + 1)
            if sub_md:
                lines.append(sub_md)
    return "\n".join(lines)


def _cell_text(cell: Tag) -> str:
    text = _inline(cell)
    text = re.sub(r"\s*\n\s*", " ", text).strip()
    return text.replace("|", "\\|")


def _table_to_md(table: Tag) -> str:
    rows: list[list[str]] = []
    first_row_is_header = False
    for tr in table.find_all("tr"):
        cells = tr.find_all(["th", "td"], recursive=False)
        if not cells:
            continue
        if not rows:
            first_row_is_header = all((c.name or "").lower() == "th" for c in cells)
        rows.append([_cell_text(c) for c in cells])
    if not rows:
        return ""
    width = max(len(r) for r in rows)
    rows = [r + [""] * (width - len(r)) for r in rows]

    def fmt(cells: list[str]) -> str:
        return "| " + " | ".join(cells) + " |"

    if first_row_is_header:
        header, body = rows[0], rows[1:]
    else:
        # 原表没有表头（全是 <td>）：用空表头占位，数据行全部放正文，避免把第一行数据当表头
        header, body = [""] * width, rows
    out = [fmt(header), "| " + " | ".join(["---"] * width) + " |"]
    out.extend(fmt(r) for r in body)
    return "\n".join(out)


def _pre_to_md(node: Tag) -> str:
    code_child = node.find("code")
    lang = ""
    for holder in (code_child, node):
        if holder is None:
            continue
        for cls in holder.get("class") or []:
            m = re.match(r"(?:language|lang)-([A-Za-z0-9_+#.-]+)", str(cls))
            if m:
                lang = m.group(1)
                break
        if lang:
            break
    target = code_child if code_child is not None else node
    for br in target.find_all("br"):
        br.replace_with("\n")
    code = target.get_text().strip("\n")
    if not code.strip():
        return ""
    fence = "```"
    while fence in code:
        fence += "`"
    return f"{fence}{lang}\n{code}\n{fence}"


_BLOCK_CONTAINERS = {"div", "section", "article", "main", "header", "footer", "body", "html", "figure", "center"}


def _blocks(children: Iterable[Any]) -> list[str]:
    out: list[str] = []
    for child in children:
        if isinstance(child, Comment):
            continue
        if isinstance(child, NavigableString):
            text = _norm_inline_text(str(child)).strip()
            if text:
                out.append(text)
            continue
        if not isinstance(child, Tag):
            continue
        name = child.name.lower()
        if name in _SKIP_TAGS:
            continue
        if name in ("h1", "h2", "h3", "h4", "h5", "h6"):
            text = _norm_inline_text(_inline(child)).strip()
            if text:
                out.append(f"{'#' * int(name[1])} {text}")
            continue
        if name == "p":
            # 段内保留 <br> 换行；行尾两空格是 Markdown 硬换行，配合 nl2br 渲染成 <br>
            text = _inline(child).strip()
            if text:
                out.append(text)
            continue
        if name in _BLOCK_CONTAINERS:
            out.extend(_blocks(child.children))
            continue
        if name == "blockquote":
            inner = "\n\n".join(_blocks(child.children)).strip()
            if inner:
                quoted = "\n".join("> " + line if line.strip() else ">" for line in inner.splitlines())
                out.append(quoted)
            continue
        if name in ("ul", "ol"):
            md_list = _list_to_md(child, 0)
            if md_list:
                out.append(md_list)
            continue
        if name == "table":
            md_table = _table_to_md(child)
            if md_table:
                out.append(md_table)
            continue
        if name == "pre":
            md_code = _pre_to_md(child)
            if md_code:
                out.append(md_code)
            continue
        if name == "hr":
            out.append("---")
            continue
        if name == "img":
            src = _clean_img_src(child.get("src"))
            if src:
                out.append(f"![{_alt(child)}]({src})")
            continue
        if name == "figcaption":
            text = _norm_inline_text(_inline(child)).strip()
            if text:
                out.append(f"*{text}*")
            continue
        if name == "br":
            continue
        # 其它行内标签出现在块级位置：按段落处理
        text = _inline_children([child]).strip()
        if text:
            out.append(text)
    return out


def html_to_markdown(raw_html: str) -> str:
    """把富文本 HTML 转成 GFM 风格 Markdown（标题/段落/列表/表格/代码块/图片/链接）。"""
    if not raw_html or not raw_html.strip():
        return ""
    soup = BeautifulSoup(raw_html, "html.parser")
    for tag in soup.find_all(list(_SKIP_TAGS)):
        tag.decompose()
    blocks = [b for b in _blocks(soup.children) if b and b.strip()]
    md = "\n\n".join(blocks)
    md = re.sub(r"[ \t]+\n", "\n", md)
    md = re.sub(r"\n{3,}", "\n\n", md)
    return md.strip()


# --------------------------------------------------------------------------- #
# 图片与 Markdown 的一致性
# --------------------------------------------------------------------------- #

_MD_IMG_RE = re.compile(r"!\[[^\]]*\]\(([^)\s]+)(?:\s+\"[^\"]*\")?\)")
_HTML_IMG_RE = re.compile(r"<img\b[^>]*?\bsrc\s*=\s*[\"']([^\"']+)[\"']", re.I)


def markdown_image_urls(md: str) -> list[str]:
    """按出现顺序返回正文里引用的图片地址（去重）。"""
    found: list[str] = []
    for m in _MD_IMG_RE.finditer(md or ""):
        url = m.group(1).split("#", 1)[0]
        if url and url not in found:
            found.append(url)
    return found


def ensure_images_in_markdown(md: str, images: list[str]) -> str:
    """保证 images 里的每张图都在正文中出现：缺的按原顺序补在文末。"""
    text = md or ""
    present = set(markdown_image_urls(text))
    for m in _HTML_IMG_RE.finditer(text):
        present.add(m.group(1).split("#", 1)[0])
    missing = [u for u in (images or []) if u and u not in present]
    if not missing:
        return text
    tail = "\n\n".join(f"![图片]({u})" for u in missing)
    return f"{text.rstrip()}\n\n{tail}".strip()


# --------------------------------------------------------------------------- #
# Markdown -> 明文 / 安全 HTML
# --------------------------------------------------------------------------- #

def strip_markdown(md: str) -> str:
    """粗略去掉 Markdown 语法，用于卡片预览、纯文本检索与导出。"""
    if not md:
        return ""
    s = md
    s = re.sub(r"^\s*(?:```|~~~)[^\n]*$", "", s, flags=re.M)
    s = re.sub(r"!\[[^\]]*\]\([^)]*\)", "", s)
    s = re.sub(r"\[([^\]]+)\]\([^)]*\)", r"\1", s)
    s = re.sub(r"^\s{0,3}#{1,6}\s+", "", s, flags=re.M)
    s = re.sub(r"^\s{0,3}>\s?", "", s, flags=re.M)
    s = re.sub(r"^\s*([-*+])\s+", "", s, flags=re.M)
    s = re.sub(r"^\s*\d+\.\s+", "", s, flags=re.M)
    s = re.sub(r"^\s*\|?\s*:?-{3,}:?\s*(\|\s*:?-{3,}:?\s*)*\|?\s*$", "", s, flags=re.M)
    s = s.replace("|", " ")
    s = re.sub(r"~~([^~]+)~~", r"\1", s)
    s = re.sub(r"\*\*([^*]+)\*\*", r"\1", s)
    s = re.sub(r"(?<!\*)\*([^*\n]+)\*(?!\*)", r"\1", s)
    s = re.sub(r"`([^`\n]+)`", r"\1", s)
    s = re.sub(r"[ \t]+", " ", s)
    s = re.sub(r"\n{3,}", "\n\n", s)
    return s.strip()


def markdown_to_html(md: str) -> str:
    """Markdown -> 可安全插入页面的 HTML（GFM 表格 / 围栏代码 / 换行保留）。"""
    if not md:
        return ""
    html = _md_renderer().convert(md)
    cleaned = bleach.clean(
        html,
        tags=_ALLOWED_TAGS,
        attributes=_ALLOWED_ATTRS,
        protocols=_ALLOWED_PROTOCOLS,
        strip=True,
    )
    # 无表头表格（空表头占位）渲染后把整行空 thead 去掉，避免一条空白灰带
    cleaned = re.sub(r"<thead>\s*<tr>(\s*<th[^>]*></th>)+\s*</tr>\s*</thead>\s*", "", cleaned)
    # 表格外包一层横向滚动容器；图片懒加载；外链新窗口打开
    cleaned = cleaned.replace("<table>", '<div class="md-table-wrap"><table>').replace("</table>", "</table></div>")
    cleaned = cleaned.replace("<img ", '<img loading="lazy" ')
    cleaned = cleaned.replace("<a href=", '<a target="_blank" rel="noopener noreferrer" href=')
    return cleaned.strip()
