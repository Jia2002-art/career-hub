"""career-hub 命令行入口。

用法：
    python run.py sample                  # 用样例数据跑通全链路
    python run.py nowcoder                 # 牛客匿名采集面经（低频小批量，默认 8 篇 / 16 次请求上限）
    python run.py import <文件或目录> ...  # 导入公开帖子文本并自动导出
    python run.py web                     # 一键启动本地 Web + 自动开浏览器 + 全局快捷键 Ctrl+Alt+J
    python run.py tray                    # 启动本地 Web + 系统托盘常驻 + 全局快捷键（Windows）
    python run.py desktop                 # 本机桌面窗口模式（未装 pywebview 自动降级浏览器）
    python run.py mcp                     # 启动 MCP stdio 工具层（供 Agent 调用）
    python run.py refresh-images          # 为库内已标记有图的帖子补原图直链（低频）
    python run.py refresh-content         # 把旧帖重抓富文本并转 Markdown（表格/代码/图片）
    python run.py ocr --type 简历 --limit 2  # 对带图帖子做离线看图摘录（OCR，CPU 本地）
    python run.py styles                  # 列出简历风格档案
    python run.py build-resume <简历稿> --style backend-impact [--role 后端开发] [--out 路径]
    python run.py reclassify              # 按当前规则离线重分类库内帖子
    python run.py export                  # 仅重新导出素材库
    python run.py stats                   # 查看分类统计
    python run.py profile                 # 查看用户画像与命中的帖子
    python run.py apps                    # 投递记录概览：漏斗 / 版本通过率 / 调整建议
    python run.py capture                 # 立即截屏识别，生成一条待确认投递草稿
    python run.py hotkey                  # 全局快捷键 Ctrl+Alt+J 截屏识别（需 Web 服务在跑）
    python run.py clear --yes             # 清空本地库
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))

from career_hub.applications import ApplicationStore  # noqa: E402
from career_hub.nowcoder import DEFAULT_QUERIES  # noqa: E402
from career_hub.pipeline import (  # noqa: E402
    run_export, run_import, run_nowcoder, run_ocr, run_reclassify, run_refresh_content,
    run_refresh_images,
)
from career_hub.profile import Profile, match_post, profile_summary  # noqa: E402
from career_hub.resume_builder import build_resume, list_styles  # noqa: E402
from career_hub.resume_store import ResumeStore  # noqa: E402
from career_hub.store import Store  # noqa: E402

DB_PATH = ROOT / "data" / "career_hub.db"
RESUME_DB_PATH = ROOT / "data" / "resumes.db"
EXPORT_DIR = ROOT / "data" / "exports"
RAW_DIR = ROOT / "data" / "raw"
SAMPLE_DIR = ROOT / "sample_data"


def _setup_console() -> None:
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            try:
                stream.reconfigure(encoding="utf-8")
            except Exception:
                pass


def main() -> None:
    _setup_console()
    parser = argparse.ArgumentParser(description="计算机实习/秋招帖子分类与简历素材库")
    sub = parser.add_subparsers(dest="cmd", required=True)

    sub.add_parser("sample", help="导入样例数据跑通全链路")
    p_nc = sub.add_parser("nowcoder", help="牛客匿名公开面经低频增量采集")
    p_nc.add_argument("--query", action="append", dest="queries", help="搜索关键词，可重复传入")
    p_nc.add_argument("--pages", type=int, default=1, help="每个关键词搜索页数（默认 1，上限 3）")
    p_nc.add_argument("--max-details", type=int, default=8, help="本轮最多拉取详情篇数（默认 8，上限 30）")
    p_nc.add_argument("--delay", type=float, default=2.0, help="请求间隔秒（默认 2.0，下限 0.8）")
    p_nc.add_argument("--max-requests", type=int, default=16, help="本轮总请求预算（默认 16，上限 40）")
    p_nc.add_argument("--no-tag", action="store_true", help="不限定「面经」标签，便于搜简历/项目帖")
    p_import = sub.add_parser("import", help="导入 JSON/CSV/Markdown/TXT/HTML")
    p_import.add_argument("paths", nargs="+")
    p_img = sub.add_parser("refresh-images", help="为库内有图但缺链接的帖子补原图直链")
    p_img.add_argument("--max-posts", type=int, default=5, help="最多补几篇（默认 5，上限 10）")
    p_img.add_argument("--delay", type=float, default=2.0, help="请求间隔秒（下限 2.0）")
    p_img.add_argument("--max-requests", type=int, default=8, help="总请求上限（默认 8，上限 16）")
    p_rich = sub.add_parser("refresh-content", help="把旧帖重新抓取富文本并转成 Markdown（表格/代码/图片）")
    p_rich.add_argument("--max-posts", type=int, default=30, help="最多回填几篇（默认 30）")
    p_rich.add_argument("--delay", type=float, default=2.0, help="请求间隔秒（下限 2.0）")
    p_rich.add_argument("--max-requests", type=int, default=40, help="总请求上限（默认 40）")
    p_ocr = sub.add_parser("ocr", help="对带图帖子做离线看图摘录（OCR）")
    p_ocr.add_argument("--fingerprint", default="", help="只处理指定帖子（详情页指纹）")
    p_ocr.add_argument("--type", dest="ctype", default="", help="只处理某内容类型，如 简历")
    p_ocr.add_argument("--limit", type=int, default=1, help="本次最多处理几篇帖子（默认 1）")
    p_ocr.add_argument("--max-images", type=int, default=4, help="每篇最多识别几张图（默认 4）")
    p_ocr.add_argument("--force", action="store_true", help="已摘录过的图片也重新识别")
    sub.add_parser("reclassify", help="按当前规则离线重分类并重新导出")
    sub.add_parser("styles", help="列出简历风格档案")
    p_build = sub.add_parser("build-resume", help="按风格档案生成简历 Markdown")
    p_build.add_argument("file", help="简历草稿文件（txt / md）")
    p_build.add_argument("--style", default="backend-impact", help="风格 id，见 python run.py styles")
    p_build.add_argument("--role", default="", help="目标岗位，用于推荐风格")
    p_build.add_argument("--out", default="", help="输出路径（默认 data/exports/resume_<style>.md）")
    sub.add_parser("export", help="重新导出分类索引与 Markdown 素材库")
    sub.add_parser("stats", help="打印分类统计")
    sub.add_parser("profile", help="查看用户画像与命中的帖子")
    p_web = sub.add_parser("web", help="一键启动本地 Web（自动开浏览器 + 合并全局快捷键）")
    p_web.add_argument("--port", type=int, default=8000)
    p_web.add_argument("--tab", default="", help="默认打开的页签（如 posts/apps/chat/jobs）")
    p_web.add_argument("--no-open", action="store_true", help="启动后不自动打开浏览器")
    p_web.add_argument("--no-hotkey", action="store_true", help="不同时启动全局快捷键 Ctrl+Alt+J")
    p_web.add_argument("--tray", action="store_true", help="驻留 Windows 系统托盘图标")
    p_tray = sub.add_parser("tray", help="启动本地 Web + 系统托盘常驻 + 全局快捷键（等价于 web --tray）")
    p_tray.add_argument("--port", type=int, default=8000)
    p_tray.add_argument("--tab", default="", help="默认打开的页签（如 posts/apps/chat/jobs）")
    p_tray.add_argument("--no-open", action="store_true", help="启动后不自动打开浏览器")
    p_tray.add_argument("--no-hotkey", action="store_true", help="不同时启动全局快捷键 Ctrl+Alt+J")
    p_desktop = sub.add_parser("desktop", help="本机桌面窗口模式（可选 pywebview，未装则降级浏览器）")
    p_desktop.add_argument("--port", type=int, default=8000)
    sub.add_parser("apps", help="查看投递记录、漏斗、版本通过率与调整建议")
    sub.add_parser("capture", help="立即截屏识别并生成一条待确认投递草稿")
    p_hotkey = sub.add_parser("hotkey", help="启动全局快捷键截屏识别（Ctrl+Alt+J，需 Web 服务在跑）")
    p_hotkey.add_argument("--port", type=int, default=8000)
    sub.add_parser("mcp", help="启动 MCP stdio 工具层")
    p_clear = sub.add_parser("clear", help="清空本地数据库")
    p_clear.add_argument("--yes", action="store_true")

    args = parser.parse_args()

    if args.cmd == "mcp":
        from career_hub.mcp_server import serve
        serve()
        return

    if args.cmd == "hotkey":
        from career_hub.hotkey import listen
        sys.exit(listen(args.port))

    if args.cmd == "desktop":
        from career_hub.desktop import run_desktop
        sys.exit(run_desktop(args.port))

    store = Store(DB_PATH)

    if args.cmd in ("web", "tray"):
        from career_hub.launcher import run_web
        sys.exit(run_web(
            port=args.port,
            tab=args.tab,
            open_browser=not args.no_open,
            enable_hotkey=not args.no_hotkey,
            tray=(args.cmd == "tray" or getattr(args, "tray", False)),
        ))

    if args.cmd == "clear":
        if not args.yes:
            print("需确认清空：python run.py clear --yes")
            return
        store.clear_all()
        print("已清空本地库。")
        return

    if args.cmd == "sample":
        result = run_import(store, [SAMPLE_DIR], source="sample_data")
        print("样例导入完成：", json.dumps(result, ensure_ascii=False))
    elif args.cmd == "nowcoder":
        result = run_nowcoder(
            store,
            queries=args.queries or DEFAULT_QUERIES,
            pages=min(max(1, args.pages), 3),
            max_details=min(max(1, args.max_details), 30),
            delay=args.delay,
            max_requests=min(max(1, args.max_requests), 40),
            tag_id=None if args.no_tag else 818,
            raw_dir=RAW_DIR,
        )
        print("牛客采集完成：", json.dumps(result, ensure_ascii=False))
    elif args.cmd == "import":
        paths = [Path(p) for p in args.paths]
        missing = [str(p) for p in paths if not p.exists()]
        if missing:
            print("路径不存在：", ", ".join(missing))
            sys.exit(1)
        result = run_import(store, paths)
        print("导入完成：", json.dumps(result, ensure_ascii=False))
    elif args.cmd == "refresh-images":
        result = run_refresh_images(
            store, max_posts=args.max_posts, delay=args.delay, max_requests=args.max_requests
        )
        print("补图完成：", json.dumps(result, ensure_ascii=False))
    elif args.cmd == "refresh-content":
        result = run_refresh_content(
            store, max_posts=args.max_posts, delay=args.delay, max_requests=args.max_requests
        )
        print("富文本回填完成：", json.dumps(result, ensure_ascii=False))
    elif args.cmd == "ocr":
        result = run_ocr(
            store, fingerprint=args.fingerprint, content_type=args.ctype,
            limit=args.limit, max_images=args.max_images, force=args.force,
        )
        print("看图摘录完成：", json.dumps(result, ensure_ascii=False))
        if result.get("error"):
            sys.exit(1)
    elif args.cmd == "reclassify":
        print("离线重分类完成：", json.dumps(run_reclassify(store), ensure_ascii=False))
    elif args.cmd == "export":
        pass
    elif args.cmd == "stats":
        print(json.dumps(store.stats(), ensure_ascii=False, indent=2))
        return
    elif args.cmd == "profile":
        prof = Profile.from_dict(store.load_profile())
        print("我的画像：", profile_summary(prof))
        posts = store.load_posts()
        if prof.is_empty:
            print("画像为空：在 Web 的「我的画像」里填目标岗位/技术栈后，帖子会被标记匹配度。")
            return
        pairs = [(p, match_post(p, prof)) for p in posts]
        matched = [(p, m) for p, m in pairs if m["matched"]]
        print(f"命中 {len(matched)} / {len(posts)} 篇")
        for p, m in sorted(matched, key=lambda x: -x[1]["score"])[:10]:
            labels = "、".join(h["label"] for h in m["hits"])
            print(f"  [{m['percent']:3d}] {p.content_type} | {(p.title or '(无标题)')[:34]} | {labels}")
        return
    elif args.cmd == "styles":
        data = list_styles(store)
        for s in data["styles"]:
            print(f"- {s['id']}: {s['name']}")
            print(f"    {s['tagline']}")
            print(f"    篇幅建议：每条 ≤{s['max_bullet_chars']} 字 / 每段 ≤{s['max_bullets_per_section']} 条")
        return
    elif args.cmd == "build-resume":
        src = Path(args.file)
        if not src.is_file():
            print(f"文件不存在：{src}")
            sys.exit(1)
        try:
            result = build_resume(src.read_text(encoding="utf-8"), args.style, args.role, store)
        except ValueError as exc:
            print(str(exc))
            sys.exit(1)
        out = Path(args.out) if args.out else EXPORT_DIR / f"resume_{args.style}.md"
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(result["markdown"], encoding="utf-8")
        st = result["stats"]
        print(f"已按「{result['style']['name']}」生成：{out}")
        print(f"  字数 {st['chars_in']} → {st['chars_out']} · 条目 {st['bullets']} · 改写 {st['rewritten_bullets']}"
              f" · 变更 {st['changes']} 处 · 待补 {st['pending']} 项")
        if result["recommended_style"] and result["recommended_style"] != args.style:
            print(f"  提示：按目标岗位「{args.role}」推荐风格 {result['recommended_style']}")
        return

    elif args.cmd in ("apps", "capture"):
        resumes = ResumeStore(RESUME_DB_PATH)
        apps = ApplicationStore(RESUME_DB_PATH, resumes=resumes)
        if args.cmd == "capture":
            from career_hub.screen_capture import capture_and_extract
            known = [r["company"] for r in apps.list(include_drafts=True) if r.get("company")]
            data = capture_and_extract(known_companies=known)
            draft = apps.create(
                {
                    "company": data.get("company", ""),
                    "position": data.get("position", ""),
                    "channel": data.get("channel", ""),
                    "applied_at": data.get("applied_at", ""),
                },
                source="screen_ocr", needs_review=True, ocr_text=(data.get("text") or "")[:8000],
            )
            dup = apps.find_similar(draft.get("company", ""), draft.get("position", ""))
            print("已生成待确认草稿：", draft["id"])
            print(f"  公司：{data.get('company') or '（未识别）'}")
            print(f"  岗位：{data.get('position') or '（未识别）'}")
            print(f"  渠道：{data.get('channel') or '（未识别）'}")
            print(f"  日期：{data.get('applied_at')}")
            print(f"  OCR：{data.get('lines')} 行，用时 {data.get('elapsed')}s，截图 {data.get('capture')}")
            if dup:
                print(f"  ⚠ 可能重复：{dup['company']} · {dup['position']}（{dup['applied_at']}）")
            print("到 Web「投递追踪」页顶部核对确认。")
            return
        st = apps.stats()
        t = st["totals"]
        print(
            f"投递 {t['applications']} 份（进行中 {t['active']} · Offer {t['offer']} · "
            f"未通过 {t['rejected']} · 已放弃 {t['withdrawn']} · 草稿 {t['drafts']}）"
        )
        for row in st["funnel"]:
            print(
                f"  {row['label']:<6} {row['reached']:>3} 份  相对上一步 {round(row['from_prev']*100):>3}%  "
                f"相对投递 {round(row['from_start']*100):>3}%"
            )
        if st["by_version"]:
            print("按简历版本：")
            for g in st["by_version"]:
                rate = f"{round(g['screening_rate']*100)}%" if g["applications"] else "-"
                print(
                    f"  {g['label']:<28} 投 {g['applications']:>2} · 初筛通过 {g['screening_passed']:>2} ({rate})"
                    f" · 进面 {g['interview_reached']:>2} · Offer {g['offer']}"
                )
        if st["suggestions"]:
            print("调整建议：")
            for s in st["suggestions"]:
                tag = {"high": "高", "mid": "中", "info": "提示"}.get(s["level"], "")
                print(f"  [{tag}] {s['title']}")
                print(f"        {s['detail']}")
                for act in s.get("actions", [])[:2]:
                    print(f"        - {act}")
        return

    outputs = run_export(store, EXPORT_DIR)
    print("导出文件：")
    for key, path in outputs.items():
        print(f"  {key}: {path}")
    stats = store.stats()
    print(f"当前库存：{stats['posts']} 篇帖子 / {stats['snippets']} 条片段 / 需补 OCR {stats['needs_ocr']} 篇")
    print("内容类型分布：", json.dumps(stats["content_type"], ensure_ascii=False))


if __name__ == "__main__":
    main()
