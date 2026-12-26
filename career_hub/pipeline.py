"""主流程：导入 -> 去重 -> 分类 -> 片段抽取 -> 入库 -> 导出。"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from .classifier import classify_post
from .exporter import export_all
from .extractor import extract_snippets
from .importers import dedupe, import_path
from .nowcoder import NowcoderCollector, save_raw_report
from .store import Store


def run_import(store: Store, paths: list[Path], source: str = "") -> dict[str, Any]:
    raw: list = []
    for path in paths:
        raw.extend(import_path(path))
    unique, removed = dedupe(raw)
    snippets_by_post = {}
    for post in unique:
        classify_post(post)
        snippets_by_post[post.fingerprint] = extract_snippets(post)
    inserted = store.save_posts(
        unique, snippets_by_post,
        source=source or ",".join(p.name for p in paths),
        total=len(raw), duplicates=removed,
    )
    return {
        "read": len(raw),
        "duplicates": removed,
        "inserted": inserted,
        "classified": len(unique),
        "snippets": sum(len(v) for v in snippets_by_post.values()),
    }


def run_export(store: Store, out_dir: Path) -> dict[str, Path]:
    return export_all(store, out_dir)


def run_nowcoder(store: Store, queries: list[str], pages: int = 1, max_details: int = 8,
                 delay: float = 2.0, tag_id: int | None = 818,
                 max_requests: int = 16, raw_dir: Path | None = None) -> dict[str, Any]:
    """牛客匿名公开面经：采集 -> 分类 -> 抽取 -> 入库 -> 原始落盘。"""
    existing = {p.fingerprint for p in store.load_posts()}
    collector = NowcoderCollector(delay=delay, max_requests=max_requests)
    posts, report = collector.collect(
        queries, pages=pages, max_details=max_details, existing=existing, tag_id=tag_id
    )
    snippets_by_post = {}
    for post in posts:
        classify_post(post)
        snippets_by_post[post.fingerprint] = extract_snippets(post)
    report["inserted"] = store.save_posts(
        posts, snippets_by_post, source="nowcoder", total=len(posts), duplicates=0
    )
    report["snippets"] = sum(len(v) for v in snippets_by_post.values())
    if raw_dir is not None and posts:
        report["raw_file"] = str(save_raw_report(raw_dir, report, posts))
    return report


def run_reclassify(store: Store) -> dict[str, Any]:
    """对库内已有帖子按当前规则重跑分类与片段抽取，不产生网络请求。"""
    posts = store.load_posts()
    snippets_by_post = {}
    for post in posts:
        classify_post(post)
        snippets_by_post[post.fingerprint] = extract_snippets(post)
    store.save_posts(posts, snippets_by_post, record_import=False)
    return {
        "reclassified": len(posts),
        "snippets": sum(len(v) for v in snippets_by_post.values()),
    }
