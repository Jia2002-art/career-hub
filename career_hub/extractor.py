"""从帖子正文中抽取可复用的实习/项目经历描述与量化指标。"""

from __future__ import annotations

import hashlib
import re

from .classifier import _hit_terms
from .models import Post, Snippet
from .classifier import TECH_STACK_TERMS

SECTION_HEADERS = [
    "实习经历", "实习经验", "实习内容", "工作经历", "第一段实习", "第二段实习",
    "项目经历", "项目经验", "项目内容", "个人项目", "课程项目", "项目介绍",
    "项目一", "项目二", "项目三", "项目1", "项目2", "项目3",
]

ACTION_WORDS = [
    "负责", "设计", "实现", "开发", "搭建", "重构", "优化", "引入", "接入",
    "解决", "部署", "主导", "独立完成", "编写", "改造", "落地", "维护", "构建",
]

METRIC_PATTERN = re.compile(
    r"(?:\d{1,3}(?:,\d{3})+(?:\.\d+)?|\d+(?:\.\d+)?)\s*"
    r"(?:%|％|倍|ms|s|QPS|TPS|万|亿|人|次|个|天|小时|分钟|"
    r"条|行|台|并发|GB|MB|KB|w|W|k|K|个百分点)",
    flags=re.IGNORECASE,
)

BULLET_PREFIX = re.compile(r"^\s*(?:[-*•·]|\d+[.、)]|[①②③④⑤⑥])\s*")
HEADER_PATTERN = re.compile(
    r"^\s*(?:#{1,4}\s*|【|\[)?\s*(" + "|".join(re.escape(h) for h in SECTION_HEADERS) + r")\s*(?:】|\])?\s*[：:]?\s*$"
)

NOISE_HINTS = [
    "面试官", "回答：", "我答", "加群", "私信", "领取", "点赞收藏", "关注我",
    "求内推", "资料包", "转载", "侵删", "感受：", "另外", "建议：", "复盘：", "总结：",
    "硬伤", "改法：", "注意，", "写在最后", "注册", "链接", "评论区",
]

# 简历点评/改写对照帖常见信号，用于启用受控回退扫描
REWRITE_SIGNALS = ["改后：", "改后:", "优化后：", "优化后:", "改前改后", "改前：", "改前:"]

# 帖子末尾常混入口语化结语，命中后从该位置截断，避免污染简历描述片段
TRAILING_NOTE_MARKERS = [
    "项目地址", "代码地址", "源码", "面试时重点", "记得收藏", "点赞收藏",
    "感受：", "另外", "复盘：", "总结：", "建议：",
]


def _is_header(line: str) -> str:
    m = HEADER_PATTERN.match(line.strip())
    return m.group(1) if m else ""


def _extract_metrics(text: str) -> list[str]:
    return list(dict.fromkeys(m.group(0).strip() for m in METRIC_PATTERN.finditer(text)))[:6]


def _trim_trailing_note(text: str) -> str:
    positions = [text.find(m) for m in TRAILING_NOTE_MARKERS if text.find(m) > 20]
    return text[:min(positions)].strip() if positions else text


def _looks_useful(text: str) -> bool:
    if len(text) < 18 or len(text) > 600:
        return False
    if any(h in text for h in NOISE_HINTS):
        return False
    has_action = any(w in text for w in ACTION_WORDS)
    has_tech = bool(_hit_terms(text, TECH_STACK_TERMS))
    has_metric = bool(METRIC_PATTERN.search(text))
    return has_action or has_tech or has_metric


def _fallback_rewrite_scan(post: Post, max_per_post: int) -> list[Snippet]:
    """简历点评帖常无「项目经历」标题，改为只抽带量化指标的改写范例条目。"""
    content = (post.content or "").replace("\r\n", "\n")
    snippets: list[Snippet] = []
    for raw in content.splitlines():
        text = " ".join(ln.strip() for ln in raw.splitlines() if ln.strip())
        text = _trim_trailing_note(BULLET_PREFIX.sub("", text).strip())
        if not (30 <= len(text) <= 450):
            continue
        if any(h in text for h in NOISE_HINTS):
            continue
        if not METRIC_PATTERN.search(text):
            continue
        tech = _hit_terms(text, TECH_STACK_TERMS)
        if not tech:
            continue
        kind = "实习" if ("实习" in text or "工作" in text) else "项目"
        sid = hashlib.sha1(f"{post.fingerprint}|{kind}|{text}".encode("utf-8")).hexdigest()[:12]
        snippets.append(Snippet(
            snippet_id=sid,
            post_id=post.fingerprint or post.note_id,
            post_title=post.title,
            kind=kind,
            text=text.rstrip("；;。"),
            tech_stack=tech,
            metrics=_extract_metrics(text),
            source_url=post.url,
            author=post.author,
        ))
        if len(snippets) >= max_per_post:
            break
    return snippets


def extract_snippets(post: Post, max_per_post: int = 8) -> list[Snippet]:
    """从单篇正文按「实习/项目」段落抽取描述片段。"""
    content = (post.content or "").replace("\r\n", "\n")
    lines = content.split("\n")
    snippets: list[Snippet] = []
    current_kind = ""
    buffer: list[str] = []

    def flush() -> None:
        nonlocal buffer
        if not buffer or not current_kind:
            buffer = []
            return
        # 合并同一条目内的换行，再按条目切分
        merged = "\n".join(buffer)
        raw_items = re.split(
            r"\n\s*\n|\n(?=\s*(?:[-*•·]|\d+[.、)]|[①②③④⑤⑥])\s*)", merged
        )
        for raw in raw_items:
            text = " ".join(line.strip() for line in raw.splitlines() if line.strip())
            text = _trim_trailing_note(BULLET_PREFIX.sub("", text).strip())
            if not _looks_useful(text):
                continue
            tech = _hit_terms(text, TECH_STACK_TERMS)
            metrics = _extract_metrics(text)
            sid = hashlib.sha1(f"{post.fingerprint}|{current_kind}|{text}".encode("utf-8")).hexdigest()[:12]
            snippets.append(Snippet(
                snippet_id=sid,
                post_id=post.fingerprint or post.note_id,
                post_title=post.title,
                kind=current_kind,
                text=text,
                tech_stack=tech,
                metrics=metrics,
                source_url=post.url,
                author=post.author,
            ))
            if len(snippets) >= max_per_post:
                break
        buffer = []

    for line in lines:
        header = _is_header(line)
        if header:
            flush()
            current_kind = "实习" if "实习" in header or "工作" in header else "项目"
            continue
        if current_kind and line.strip():
            buffer.append(line)
        elif current_kind and not line.strip() and buffer:
            flush()
    flush()
    if not snippets and (post.content_type in ("简历", "项目经历", "实习经历")
                         or any(s in content for s in REWRITE_SIGNALS)):
        return _fallback_rewrite_scan(post, max_per_post)
    return snippets[:max_per_post]
