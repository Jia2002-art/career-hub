"""主流程：导入 -> 去重 -> 分类 -> 片段抽取 -> 入库 -> 导出。"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from .classifier import classify_post
from .exporter import export_all
from .extractor import extract_snippets
from .importers import dedupe, import_path
from .nowcoder import (
    DISCUSS_DETAIL_API, MOMENT_DETAIL_API, PlatformRateLimit, RequestBudgetExceeded,
    NowcoderCollector, _extract_images, looks_like_html, parse_nowcoder_url, save_raw_report,
    sync_image_markdown,
)
from .richtext import html_to_markdown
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


def run_refresh_images(store: Store, max_posts: int = 5, delay: float = 2.0,
                       max_requests: int = 8) -> dict[str, Any]:
    """为库内「有图但缺链接」的牛客帖子补原图直链；低频、增量、不重跑搜索。"""
    targets = [
        p for p in store.load_posts()
        if p.image_count > 0 and not p.images and parse_nowcoder_url(p.url)
    ][:max(1, min(max_posts, 10))]
    collector = NowcoderCollector(delay=max(2.0, delay), max_requests=max(1, min(max_requests, 16)))
    updated = 0
    total_images = 0
    stopped_reason = ""
    for post in targets:
        parsed = parse_nowcoder_url(post.url)
        if not parsed:
            continue
        kind, key = parsed
        api = f"{MOMENT_DETAIL_API}/{key}" if kind == "moment" else f"{DISCUSS_DETAIL_API}/{key}"
        try:
            detail = collector._request_json(api).get("data") or {}
        except (RequestBudgetExceeded, PlatformRateLimit) as exc:
            stopped_reason = str(exc)
            break
        except Exception as exc:
            print(f"  [warn] 补图失败 {key}：{exc}")
            continue
        images = _extract_images(detail)
        if not images:
            continue
        post.images = images
        post.image_count = max(post.image_count, len(images))
        store.save_posts([post], {}, record_import=False)
        updated += 1
        total_images += len(images)
    return {
        "targets": len(targets),
        "updated": updated,
        "images": total_images,
        "requests": collector.request_count,
        "stopped_reason": stopped_reason,
    }


def run_refresh_content(store: Store, max_posts: int = 30, delay: float = 2.0,
                        max_requests: int = 40) -> dict[str, Any]:
    """把旧版拍平成纯文本的牛客讨论帖，重新拉取富文本并转成 Markdown。

    - 只处理 ``source_file=nowcoder``、``nc:discuss`` 开头且还不是 Markdown 的帖子；
    - 低频、限预算，遇到限流立即停止；
    - 转完重新分类并重建片段，保证统计口径不受 Markdown 符号影响。
    """
    targets = [
        p for p in store.load_posts()
        if p.source_file == "nowcoder" and p.note_id.startswith("nc:discuss:")
        and p.content_format != "markdown" and parse_nowcoder_url(p.url)
    ][:max(1, min(max_posts, 60))]
    collector = NowcoderCollector(delay=max(2.0, delay), max_requests=max(1, min(max_requests, 80)))
    updated = 0
    unchanged = 0
    failed = 0
    tables = 0
    code_blocks = 0
    images = 0
    stopped_reason = ""
    for post in targets:
        parsed = parse_nowcoder_url(post.url)
        if not parsed:
            continue
        kind, key = parsed
        api = f"{MOMENT_DETAIL_API}/{key}" if kind == "moment" else f"{DISCUSS_DETAIL_API}/{key}"
        try:
            detail = collector._request_json(api).get("data") or {}
        except (RequestBudgetExceeded, PlatformRateLimit) as exc:
            stopped_reason = str(exc)
            break
        except Exception as exc:
            failed += 1
            print(f"  [warn] 富文本回填失败 {key}：{exc}")
            continue
        raw_html = ""
        for field in ("content", "richText", "newContent"):
            if looks_like_html(detail.get(field)):
                raw_html = str(detail[field])
                break
        if not raw_html:
            unchanged += 1
            continue
        md = html_to_markdown(raw_html)
        if not md:
            unchanged += 1
            continue
        if md == post.content and post.content_format == "markdown":
            unchanged += 1
            continue
        post.content = md
        post.content_format = "markdown"
        fresh_images = _extract_images(detail)
        if fresh_images:
            post.images = list(dict.fromkeys([*post.images, *fresh_images]))
        sync_image_markdown(post)
        classify_post(post)
        snippets = extract_snippets(post)
        store.save_posts([post], {post.fingerprint: snippets}, record_import=False)
        updated += 1
        if "| ---" in md:
            tables += 1
        if "```" in md:
            code_blocks += 1
        images += len(post.images)
    return {
        "targets": len(targets),
        "updated": updated,
        "unchanged": unchanged,
        "failed": failed,
        "posts_with_tables": tables,
        "posts_with_code_blocks": code_blocks,
        "images_ref": images,
        "requests": collector.request_count,
        "stopped_reason": stopped_reason,
    }


def run_ocr(store: Store, fingerprint: str = "", content_type: str = "", limit: int = 1,
            max_images: int = 4, force: bool = False) -> dict[str, Any]:
    """对带图帖子做离线看图摘录（OCR），结果按图片 URL 幂等入库。

    - fingerprint：只处理指定帖子（详情页单篇按钮用）
    - content_type：只处理某内容类型（如「简历」），空为不限
    - limit：本次最多处理几篇帖子（按 简历 → 其他 的优先级）
    - max_images：每篇最多识别几张图
    - force：已摘录过的图片也重新识别
    """
    from .ocr import CACHE_DIR, OcrUnavailable, ocr_image_url

    posts = store.load_posts()
    if fingerprint:
        targets = [p for p in posts if p.fingerprint == fingerprint]
        if not targets:
            return {"error": "not_found", "targets": 0, "posts": 0, "images": 0, "failed": 0}
        if not targets[0].images:
            return {"error": "no_images", "targets": 1, "posts": 0, "images": 0, "failed": 0}
    else:
        pool = [p for p in posts if p.images and (not content_type or p.content_type == content_type)]
        pool.sort(key=lambda p: 0 if p.content_type == "简历" else 1)
        targets = []
        for p in pool:
            done = {r["image_url"] for r in store.get_ocr(p.fingerprint)}
            if force or any(u not in done for u in p.images):
                targets.append(p)
        targets = targets[: max(1, limit)]

    posts_done = 0
    images_done = 0
    failed = 0
    errors: list[str] = []
    for post in targets:
        done = {r["image_url"] for r in store.get_ocr(post.fingerprint)}
        todo = [u for u in post.images if force or u not in done][: max(1, max_images)]
        touched = False
        for url in todo:
            try:
                info = ocr_image_url(url, cache_dir=CACHE_DIR)
            except OcrUnavailable as exc:
                return {
                    "error": "ocr_unavailable", "message": str(exc), "targets": len(targets),
                    "posts": posts_done, "images": images_done, "failed": failed,
                }
            except Exception as exc:  # 单张失败不影响其余图片
                failed += 1
                if len(errors) < 3:
                    errors.append(f"{url.split('/')[-1][:12]}: {exc}")
                continue
            store.save_ocr(post.fingerprint, url, info["text"], info["engine"])
            images_done += 1
            touched = True
        if touched:
            posts_done += 1

    return {
        "targets": len(targets),
        "posts": posts_done,
        "images": images_done,
        "failed": failed,
        "errors": errors,
    }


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
