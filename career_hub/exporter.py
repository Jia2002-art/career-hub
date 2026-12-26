"""导出分类索引与 Markdown 素材库。"""

from __future__ import annotations

import json
from collections import Counter, defaultdict
from datetime import datetime
from pathlib import Path

from .models import Post, Snippet
from .store import Store

CONTENT_TYPE_ORDER = ["面经", "简历", "实习经历", "项目经历", "秋招流程", "其他"]


def _md_escape(text: str) -> str:
    return (text or "").replace("|", "\\|").replace("\r", "").strip()


def _tags_line(post: Post) -> str:
    parts = [f"岗位:{'/'.join(post.job_tracks)}"]
    if post.tech_stack:
        parts.append("技术:" + "/".join(post.tech_stack[:10]))
    if post.companies:
        parts.append("公司:" + "/".join(post.companies[:5]))
    if post.seasons:
        parts.append("季:" + "/".join(post.seasons[:3]))
    return " · ".join(parts)


def export_all(store: Store, out_dir: Path) -> dict[str, Path]:
    out_dir.mkdir(parents=True, exist_ok=True)
    posts = store.load_posts()
    snippets = store.load_snippets()
    stats = store.stats()

    # 1. 结构化索引
    catalog = {
        "generated_at": datetime.now().isoformat(timespec="seconds"),
        "statistical_note": (
            "content_type 为单标签，各类型之和 = 帖子总数；"
            "job_tracks / tech_stack / companies / seasons 为多标签，按含该标签的帖子数统计，可重叠。"
        ),
        "stats": stats,
        "posts": [p.to_dict() for p in posts],
        "snippets": [s.to_dict() for s in snippets],
    }
    catalog_path = out_dir / "catalog.json"
    catalog_path.write_text(json.dumps(catalog, ensure_ascii=False, indent=2), encoding="utf-8")

    # 2. 分类素材库 Markdown
    by_type: dict[str, list[Post]] = defaultdict(list)
    for p in posts:
        by_type[p.content_type].append(p)

    lines = [
        "# 计算机实习 / 秋招帖子素材库",
        "",
        f"> 生成时间：{catalog['generated_at']} · 共 {len(posts)} 篇帖子 · {len(snippets)} 条实习/项目描述片段",
        ">",
        "> 统计口径：内容类型单标签；岗位、技术栈、公司、招聘季为多标签，计数可重叠。",
        "> 仅用于个人学习整理，引用请注明原作者与链接，勿商业传播。",
        "",
        "## 分类总览",
        "",
        "| 内容类型 | 帖子数 | 需补 OCR |",
        "|---|---:|---:|",
    ]
    for ctype in CONTENT_TYPE_ORDER:
        group = by_type.get(ctype, [])
        if not group:
            continue
        ocr = sum(1 for p in group if p.needs_ocr)
        lines.append(f"| {ctype} | {len(group)} | {ocr} |")
    lines.append("")

    for ctype in CONTENT_TYPE_ORDER:
        group = sorted(by_type.get(ctype, []), key=lambda p: -p.liked_count)
        if not group:
            continue
        lines += [f"## {ctype}（{len(group)}）", ""]
        for p in group:
            title = _md_escape(p.title)
            link = f" [原文]({p.url})" if p.url else ""
            lines.append(f"### {title}{link}")
            lines.append("")
            lines.append(f"- {_tags_line(p)}")
            if p.author:
                lines.append(f"- 作者：{_md_escape(p.author)}" + (f" · 点赞 {p.liked_count}" if p.liked_count else ""))
            if p.publish_time:
                lines.append(f"- 时间：{_md_escape(p.publish_time)}")
            if p.quality_flags:
                lines.append("- ⚠ 质量提示：" + "；".join(p.quality_flags))
            lines.append("")
            body = (p.content or "").strip()
            lines.append(body[:1500] + ("\n\n> [正文已截断，完整内容见 catalog.json]" if len(body) > 1500 else ""))
            lines.append("")
            lines.append("---")
            lines.append("")

    library_path = out_dir / "素材库.md"
    library_path.write_text("\n".join(lines), encoding="utf-8")

    # 3. 简历表达参考（按 实习/项目 × 技术栈）
    by_kind: dict[str, list[Snippet]] = defaultdict(list)
    for sn in snippets:
        by_kind[sn.kind].append(sn)

    ref_lines = [
        "# 简历表达参考（实习 / 项目描述片段）",
        "",
        "> 这些片段来自公开帖子，仅作**写法与结构参考**，不可直接照抄当作个人经历。",
        "> 写进简历前务必核对：本人真实职责、技术细节、指标口径与可复现证据。",
        "",
    ]
    for kind in ("实习", "项目"):
        group = by_kind.get(kind, [])
        if not group:
            continue
        ref_lines += [f"## {kind}经历（{len(group)} 条）", ""]
        by_tech: dict[str, list[Snippet]] = defaultdict(list)
        for sn in group:
            key = sn.tech_stack[0] if sn.tech_stack else "未标注技术栈"
            by_tech[key].append(sn)
        for tech, items in sorted(by_tech.items(), key=lambda kv: -len(kv[1])):
            ref_lines.append(f"### {tech}（{len(items)}）")
            ref_lines.append("")
            for sn in items:
                metrics = " · 指标:" + "/".join(sn.metrics) if sn.metrics else ""
                link = f" · [来源]({sn.source_url})" if sn.source_url else ""
                ref_lines.append(f"- [{sn.post_title}]{metrics}{link}")
                ref_lines.append(f"  > {_md_escape(sn.text)}")
            ref_lines.append("")

    ref_path = out_dir / "简历表达参考.md"
    ref_path.write_text("\n".join(ref_lines), encoding="utf-8")

    # 4. 单独统计文件，便于核对口径
    stats_path = out_dir / "stats.json"
    stats_path.write_text(json.dumps({
        "generated_at": catalog["generated_at"],
        "statistical_note": catalog["statistical_note"],
        "stats": stats,
        "top_tech_stack": Counter(stats["tech_stack"]).most_common(20),
        "top_companies": Counter(stats["companies"]).most_common(20),
    }, ensure_ascii=False, indent=2), encoding="utf-8")

    return {
        "catalog": catalog_path,
        "library": library_path,
        "references": ref_path,
        "stats": stats_path,
    }
