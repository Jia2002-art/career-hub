"""核心数据模型：帖子与可复用的实习/项目描述片段。"""

from __future__ import annotations

from dataclasses import dataclass, field, asdict
from typing import Any


@dataclass
class Post:
    note_id: str = ""
    title: str = ""
    content: str = ""
    content_format: str = "text"  # text 纯文本 / markdown 含 Markdown 结构（富文本转换或 .md 导入）
    url: str = ""
    author: str = ""
    liked_count: int = 0
    source_keyword: str = ""
    publish_time: str = ""
    image_count: int = 0
    images: list[str] = field(default_factory=list)  # 原图直链，不转存
    source_file: str = ""
    fingerprint: str = ""

    # 分类结果（多标签字段统一用 list，便于后续统计口径一致）
    content_type: str = "其他"
    job_tracks: list[str] = field(default_factory=list)
    tech_stack: list[str] = field(default_factory=list)
    companies: list[str] = field(default_factory=list)
    seasons: list[str] = field(default_factory=list)

    # 数据质量提示
    needs_ocr: bool = False
    quality_flags: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class Snippet:
    snippet_id: str = ""
    post_id: str = ""
    post_title: str = ""
    kind: str = ""  # 实习 / 项目
    text: str = ""
    tech_stack: list[str] = field(default_factory=list)
    metrics: list[str] = field(default_factory=list)
    source_url: str = ""
    author: str = ""

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)
