"""全局快捷键截屏识别（Windows）：默认 Ctrl+Alt+J。

按快捷键 → 抓当前前台窗口 → 本地 OCR → 抽公司/岗位/渠道/日期/状态信号 → 调本机 Web 接口
生成「待确认草稿」。进度与结果会用右下角置顶小提示窗反馈（点击提示可打开「投递追踪」页），
同时写一行到 data/hotkey.log；识别在后台线程里跑，不会卡住快捷键本身。

用法：先 `python run.py web` 起服务，再另开一个终端 `python run.py hotkey`（保持窗口开着）。
"""

from __future__ import annotations

import ctypes
import json
import sys
import threading
import urllib.error
import urllib.request
import webbrowser
from ctypes import wintypes
from datetime import datetime
from pathlib import Path

from .toast import Toaster

MOD_ALT = 0x0001
MOD_CONTROL = 0x0002
MOD_NOREPEAT = 0x4000
VK_J = 0x4A
WM_QUIT = 0x0012
WM_HOTKEY = 0x0312
HOTKEY_ID = 1
ROOT = Path(__file__).resolve().parents[1]
LOG_PATH = ROOT / "data" / "hotkey.log"


def _log(line: str) -> None:
    """控制台 + data/hotkey.log 双写（终端被挡住时也能事后查）。"""
    stamp = datetime.now().strftime("%H:%M:%S")
    print(f"[{stamp}] {line}", flush=True)
    try:
        LOG_PATH.parent.mkdir(parents=True, exist_ok=True)
        with LOG_PATH.open("a", encoding="utf-8") as f:
            f.write(f"{datetime.now().strftime('%Y-%m-%d %H:%M:%S')} {line}\n")
    except OSError:
        pass


_NO_PROXY_OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))


def _post_capture(port: int, text: str, timeout: float = 60.0) -> dict:
    body = json.dumps({"text": text}).encode("utf-8")
    req = urllib.request.Request(
        f"http://127.0.0.1:{port}/api/applications/capture",
        data=body,
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    with _NO_PROXY_OPENER.open(req, timeout=timeout) as res:
        return json.loads(res.read().decode("utf-8"))


def describe_capture(res: dict) -> dict:
    """把 /api/applications/capture 的响应整理成提示窗文案：{title, detail, kind}。"""
    d = res.get("draft") or {}
    dup = res.get("duplicate") or {}
    company = d.get("company") or "未识别公司"
    position = d.get("position") or "未识别岗位"
    if d.get("kind") == "update":
        action = d.get("signal_action")
        label = d.get("signal_label") or d.get("signal_stage") or ""
        prop = d.get("proposal") or {}
        if action == "fail":
            advice = "未通过，确认后结束该投递"
        elif action == "invite":
            advice = f"记录「{label or '邀约'}」（待面试，不算通过）"
        elif action == "advance":
            advice = f"推进到「{label or '下一阶段'}」"
        else:
            advice = "有状态变化，待核对"
        if prop.get("will_create"):
            advice = "未找到已有记录，确认后自动新建并" + advice
        return {
            "title": "识别为状态更新",
            "detail": f"{company} · {position}\n建议：{advice}",
            "kind": "info",
        }
    channel = d.get("channel") or "未识别渠道"
    detail = f"{company} · {position}\n渠道：{channel}"
    kind = "ok"
    if dup:
        detail += "\n可能重复：" + " ".join(
            x for x in (dup.get("company") or "", dup.get("position") or "", dup.get("applied_at") or "") if x
        )
        kind = "warn"
    return {"title": "已生成投递草稿", "detail": detail, "kind": kind}


def _process(port: int, toaster: Toaster) -> None:
    """截屏 → OCR → 调接口，并把每一步反馈到提示窗；异常都转成可见提示。"""
    from .ocr import OcrUnavailable, ocr_image_path
    from .screen_capture import grab_screen

    try:
        path = grab_screen()
        toaster.show("已截屏，正在识别文字…", "页面文字较多时约需半分钟到一分钟，完成后会再提示", "busy", 0)
        info = ocr_image_path(path)
        res = _post_capture(port, info.get("text", ""))
        msg = describe_capture(res)
        toaster.show(msg["title"], msg["detail"], msg["kind"], 7.0, clickable=True)
        _log(f"{msg['title']}：{msg['detail'].replace(chr(10), ' · ')} → 点击提示或到「投递追踪」页确认")
    except OcrUnavailable as exc:
        toaster.show("OCR 不可用", str(exc)[:140], "err", 8.0)
        _log(f"OCR 不可用：{exc}")
    except urllib.error.URLError as exc:
        toaster.show("连不上本机 Web 服务", "请先在另一个终端运行 python run.py web", "err", 8.0)
        _log(f"调用本机 Web 失败：{exc}")
    except Exception as exc:  # noqa: BLE001
        toaster.show("识别失败", f"{type(exc).__name__}: {exc}"[:140], "err", 8.0)
        _log(f"识别失败：{exc!r}")


class HotkeyListener:
    """可嵌入 Web 进程的全局快捷键监听（Windows Ctrl+Alt+J）。

    在独立后台线程跑 Win32 消息循环；支持随时 trigger_capture() 主动触发与 stop() 优雅退出。
    """

    def __init__(self, port: int = 8000, show_startup_toast: bool = False):
        self.port = port
        self.show_startup_toast = show_startup_toast
        self._busy = threading.Event()
        self._ready = threading.Event()
        self._thread: threading.Thread | None = None
        self._thread_id: int = 0
        self._toaster: Toaster | None = None
        self.ok: bool = False
        self.error: str = ""

    def start(self, timeout: float = 3.0) -> bool:
        if self._thread and self._thread.is_alive():
            return self.ok
        self._ready.clear()
        self.ok = False
        self.error = ""
        self._thread = threading.Thread(target=self._run, name="hotkey-listener", daemon=True)
        self._thread.start()
        self._ready.wait(timeout=timeout)
        return self.ok

    def trigger_capture(self) -> bool:
        """手动触发一次截屏识别（托盘菜单 / 快捷键共用）。"""
        if self._busy.is_set():
            if self._toaster:
                self._toaster.show("上一张还在识别中", "稍等完成后再试", "warn", 2.0)
            return False
        self._busy.set()
        toaster = self._toaster
        if toaster is None:
            apps_url = f"http://127.0.0.1:{self.port}/?tab=apps"
            toaster = Toaster(on_click=lambda: webbrowser.open(apps_url))
            self._toaster = toaster
        toaster.show("正在截屏…", "", "busy", 0)

        def job() -> None:
            try:
                _process(self.port, toaster)
            finally:
                self._busy.clear()

        threading.Thread(target=job, name="capture-worker", daemon=True).start()
        return True

    def stop(self) -> None:
        tid = self._thread_id
        if tid and sys.platform == "win32":
            try:
                ctypes.windll.user32.PostThreadMessageW(tid, WM_QUIT, 0, 0)
            except Exception:
                pass
        if self._thread and self._thread.is_alive():
            self._thread.join(timeout=2.0)
        if self._toaster:
            self._toaster.close()
            self._toaster = None

    def _run(self) -> None:
        if sys.platform != "win32":
            self.error = "全局快捷键目前只支持 Windows。"
            self._ready.set()
            return
        try:
            user32 = ctypes.windll.user32
            kernel32 = ctypes.windll.kernel32
        except AttributeError:
            self.error = "全局快捷键目前只支持 Windows。"
            self._ready.set()
            return

        self._thread_id = int(kernel32.GetCurrentThreadId())
        if not user32.RegisterHotKey(None, HOTKEY_ID, MOD_CONTROL | MOD_ALT | MOD_NOREPEAT, VK_J):
            self.error = "注册快捷键失败：Ctrl+Alt+J 可能已被其他程序（或另一个 career-hub hotkey）占用。"
            self._ready.set()
            return

        apps_url = f"http://127.0.0.1:{self.port}/?tab=apps"
        self._toaster = Toaster(on_click=lambda: webbrowser.open(apps_url))
        self.ok = True
        self._ready.set()
        if self.show_startup_toast:
            self._toaster.show("截屏识别已启动", "在招聘页面/邮件页按 Ctrl+Alt+J，识别结果会在这里提示", "info", 4.0)

        msg = wintypes.MSG()
        try:
            while user32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
                if msg.message == WM_HOTKEY and msg.wParam == HOTKEY_ID:
                    self.trigger_capture()
        finally:
            try:
                user32.UnregisterHotKey(None, HOTKEY_ID)
            except Exception:
                pass
            if self._toaster:
                self._toaster.close()
                self._toaster = None


def listen(port: int = 8000) -> int:
    listener = HotkeyListener(port=port, show_startup_toast=True)
    if not listener.start():
        print(listener.error)
        return 1

    print("截屏识别已启动：按 Ctrl+Alt+J 截取当前窗口并生成投递草稿（Ctrl+C 退出）", flush=True)
    try:
        while listener._thread and listener._thread.is_alive():
            listener._thread.join(timeout=0.5)
    except KeyboardInterrupt:
        print("\n已退出。")
    finally:
        listener.stop()
    return 0


if __name__ == "__main__":
    sys.exit(listen(int(sys.argv[1]) if len(sys.argv) > 1 else 8000))
