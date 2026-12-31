"""真机 Edge + 真实 unpacked 扩展（extension/dist）+ 持久化登录态（data/browser_profile）联调测试脚本。

用法示例：
  1) 首次登录某招聘平台（保存 Cookie 到 data/browser_profile）：
     python scripts/live_extension_test.py --url "https://app.mokahr.com/..." --wait-login 90

  2) 自动触发真实扩展执行诊断 / 清空 / 快速填充 / 补充空项 / 回存，并输出完整 JSON + 截图：
     python scripts/live_extension_test.py --url "https://app.mokahr.com/..." --action diag
     python scripts/live_extension_test.py --url "https://app.mokahr.com/..." --action fill
     python scripts/live_extension_test.py --url "https://app.mokahr.com/..." --action clear,fill
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path
from typing import Any

from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parents[1]
EXT_DIST = ROOT / "extension" / "dist"
PROFILE_DIR = ROOT / "data" / "browser_profile"
DEFAULT_SHOT = ROOT / "data" / "live_test_latest.png"


def _find_extension_sw(context, timeout_sec: float = 10.0):
    deadline = time.time() + timeout_sec
    while time.time() < deadline:
        for sw in context.service_workers:
            if sw.url.startswith("chrome-extension://"):
                return sw
        time.sleep(0.25)
    return None


def _send_to_target_tab(sw, target_host: str, message: dict[str, Any]) -> dict[str, Any]:
    return sw.evaluate(
        """async ({ host, msg }) => {
            const tabs = await chrome.tabs.query({});
            const tab =
                tabs.find(t => (t.url || '').includes(host)) ||
                tabs.find(t => t.active && !(t.url || '').startsWith('http://127.0.0.1')) ||
                tabs[0];
            if (!tab || !tab.id) return { success: false, error: 'no target tab' };
            try {
                return await chrome.tabs.sendMessage(tab.id, msg);
            } catch (err) {
                return { success: false, error: String(err) };
            }
        }""",
        {"host": target_host, "msg": message},
    )


def _sync_career_hub_profile(sw) -> dict[str, Any]:
    return sw.evaluate(
        """async () => {
            try {
                const resp = await fetch('http://127.0.0.1:8000/api/extension/jah-sync', { cache: 'no-store' });
                if (!resp.ok) return { ok: false, status: resp.status };
                const data = await resp.json();
                if (data && data.profile) {
                    await chrome.storage.local.set({ userProfile: data.profile });
                    return { ok: true, name: data.profile.personal?.name || '' };
                }
                return { ok: false, error: 'no profile in response' };
            } catch (err) {
                return { ok: false, error: String(err) };
            }
        }"""
    )


def _wait_for_form_inputs(page, timeout_sec: float = 15.0, min_inputs: int = 10) -> int:
    deadline = time.time() + timeout_sec
    count = 0
    while time.time() < deadline:
        try:
            count = page.evaluate(
                """() => Array.from(document.querySelectorAll('input:not([type="hidden"]), textarea, select, [role="combobox"]'))
                    .filter(el => { const r = el.getBoundingClientRect(); return r.width > 0 && r.height > 0; }).length"""
            )
            if count >= min_inputs:
                # 等待 SPA 异步拉取服务器草稿数据完成，避免拉取结果回写覆盖刚填的表单
                time.sleep(3.5)
                return count
        except Exception:
            pass
        time.sleep(0.5)
    return count


def main() -> int:
    parser = argparse.ArgumentParser(description="真实 Edge + 扩展实网联调测试")
    parser.add_argument("--url", required=True, help="目标网申页面 URL")
    parser.add_argument(
        "--action",
        default="diag",
        help="逗号分隔的动作序列: diag, clear, fill, fill-empty, harvest（默认 diag）",
    )
    parser.add_argument("--wait-login", type=int, default=0, help="打开页面后等待人工登录的秒数（登录态会自动保留在 data/browser_profile）")
    parser.add_argument("--screenshot", default=str(DEFAULT_SHOT), help="截图保存路径")
    parser.add_argument("--headless", action="store_true", help="无头模式（仅用于已登录后的快速复测）")
    args = parser.parse_args()

    if not (EXT_DIST / "manifest.json").exists():
        print(f"ERROR: 未找到 {EXT_DIST / 'manifest.json'}，请先执行 npm --prefix extension run build", file=sys.stderr)
        return 1

    PROFILE_DIR.mkdir(parents=True, exist_ok=True)
    ext_path = str(EXT_DIST.resolve())

    with sync_playwright() as p:
        context = p.chromium.launch_persistent_context(
            user_data_dir=str(PROFILE_DIR.resolve()),
            channel="msedge",
            headless=args.headless,
            ignore_default_args=["--disable-extensions"],
            args=[
                f"--disable-extensions-except={ext_path}",
                f"--load-extension={ext_path}",
                "--no-first-run",
                "--no-default-browser-check",
            ],
            viewport={"width": 1360, "height": 900},
        )
        try:
            sw = _find_extension_sw(context, timeout_sec=12.0)
            if not sw:
                print("ERROR: 未检测到扩展 background service worker（请确认 extension/dist 可正常加载）", file=sys.stderr)
                return 2

            sync_res = _sync_career_hub_profile(sw)
            print(f"[sync] {json.dumps(sync_res, ensure_ascii=False)}")

            page = context.pages[0] if context.pages else context.new_page()
            page.bring_to_front()
            page.goto(args.url, wait_until="domcontentloaded", timeout=30000)

            from urllib.parse import urlparse
            target_host = urlparse(args.url).netloc

            if args.wait_login > 0:
                print(f"[wait-login] 请在弹出的 Edge 窗口中完成登录（检测到表单出现会自动继续，最多等待 {args.wait_login} 秒）...", flush=True)
                deadline = time.time() + args.wait_login
                while time.time() < deadline:
                    try:
                        cnt = page.evaluate(
                            """() => Array.from(document.querySelectorAll('input:not([type="hidden"]), textarea, select, [role="combobox"]'))
                                .filter(el => { const r = el.getBoundingClientRect(); return r.width > 0 && r.height > 0; }).length"""
                        )
                        if cnt >= 10:
                            print(f"[wait-login] 已检测到表单页（{cnt} 个控件），继续执行测试...", flush=True)
                            time.sleep(1.5)
                            break
                    except Exception:
                        pass
                    time.sleep(1.0)
            else:
                visible_cnt = _wait_for_form_inputs(page, timeout_sec=15.0)
                print(f"[page] title={page.title()!r} url={page.url} visible_inputs={visible_cnt}")

            actions = [a.strip() for a in args.action.split(",") if a.strip()]
            for act_raw in actions:
                act = act_raw.lower()
                sw = _find_extension_sw(context, timeout_sec=10.0) or sw
                if act.startswith("shot:"):
                    tag = act_raw.split(":", 1)[1].strip() or "step"
                    p = Path("data") / f"live_{tag}.png"
                    p.parent.mkdir(parents=True, exist_ok=True)
                    page.screenshot(path=str(p), full_page=True)
                    print(f"[shot:{tag}] saved to {p}", flush=True)
                    continue
                if act == "popups":
                    popups = page.evaluate(
                        """() => {
                            const out = [];
                            for (const el of document.querySelectorAll('div, ul, section, [role="listbox"], [role="menu"]')) {
                                const s = getComputedStyle(el);
                                if (s.display === 'none' || s.visibility === 'hidden' || s.opacity === '0') continue;
                                if (s.position !== 'fixed' && s.position !== 'absolute') continue;
                                const r = el.getBoundingClientRect();
                                if (r.width < 80 || r.height < 28 || r.width > window.innerWidth * 0.9) continue;
                                const cls = String(el.className || '');
                                if (!/(dropdown|popup|popover|menu|listbox|select-menu|calendar|picker)/i.test(cls) &&
                                    !['listbox', 'menu', 'tree'].includes((el.getAttribute('role') || '').toLowerCase())) continue;
                                out.push({ cls: cls.slice(0, 120), rect: { x: Math.round(r.x), y: Math.round(r.y), w: Math.round(r.width), h: Math.round(r.height) }, text: (el.innerText || '').trim().slice(0, 120) });
                            }
                            return out;
                        }"""
                    )
                    print(f"[action:popups] {json.dumps(popups, ensure_ascii=False, indent=2)}", flush=True)
                    continue
                if act == "diag":
                    res = _send_to_target_tab(sw, target_host, {"type": "EXPORT_DOM_DIAGNOSTICS"})
                elif act == "upload":
                    res = _send_to_target_tab(sw, target_host, {"type": "UPLOAD_RESUME_ONLY"})
                elif act == "clear":
                    res = _send_to_target_tab(sw, target_host, {"type": "CLEAR_FORM"})
                elif act == "fill":
                    res = _send_to_target_tab(sw, target_host, {"type": "FILL_FORM", "payload": {"onlyEmpty": False}})
                elif act == "fill-empty":
                    res = _send_to_target_tab(sw, target_host, {"type": "FILL_FORM", "payload": {"onlyEmpty": True}})
                elif act == "harvest":
                    res = _send_to_target_tab(sw, target_host, {"type": "HARVEST_FILLED_FIELDS"})
                else:
                    res = {"success": False, "error": f"unknown action: {act}"}
                print(f"[action:{act}] {json.dumps(res, ensure_ascii=False, indent=2)}", flush=True)
                time.sleep(1.0)

            shot_path = Path(args.screenshot)
            shot_path.parent.mkdir(parents=True, exist_ok=True)
            page.screenshot(path=str(shot_path), full_page=True)
            print(f"[screenshot] saved to {shot_path}")
        finally:
            context.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
