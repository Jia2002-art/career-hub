"""本地 Web 一站式启动器：Web 服务 + 自动开浏览器 + 全局快捷键 + 可选系统托盘。

- 重复启动检测：如果本机该端口已在运行 Career Hub，直接打开浏览器并退出，避免端口冲突报错
- 就绪后再开浏览器：轮询 /api/stats 确认 FastAPI 已可访问，避免白屏或连接被拒
- 合并全局快捷键：Windows 下默认同时启动 Ctrl+Alt+J 截屏识别（--no-hotkey 可关），不再需要第二个终端
- 可选系统托盘（--tray / python run.py tray）：零额外依赖，支持 pythonw.exe 无黑框后台常驻
"""

from __future__ import annotations

import ctypes
import json
import socket
import sys
import threading
import time
import urllib.error
import urllib.request
import webbrowser
from ctypes import wintypes
from pathlib import Path

from .hotkey import HotkeyListener
from .tray import TrayAction, TrayApp, is_supported as tray_supported

ROOT = Path(__file__).resolve().parents[1]
SERVER_LOG_PATH = ROOT / "data" / "server.log"

VALID_TABS = {"posts", "profile", "stats", "resumes", "generate", "diagnose", "apps", "jobs", "autofill", "chat"}


def build_url(port: int, tab: str = "") -> str:
    base = f"http://127.0.0.1:{port}"
    t = (tab or "").strip().lower()
    if t and t != "posts" and t in VALID_TABS:
        return f"{base}/?tab={t}"
    return base


def is_port_open(port: int, host: str = "127.0.0.1", timeout: float = 0.25) -> bool:
    try:
        with socket.create_connection((host, port), timeout=timeout):
            return True
    except OSError:
        return False


_NO_PROXY_OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))


def is_career_hub_running(port: int, host: str = "127.0.0.1", timeout: float = 0.8) -> bool:
    url = f"http://{host}:{port}/api/stats"
    try:
        req = urllib.request.Request(url, method="GET")
        with _NO_PROXY_OPENER.open(req, timeout=timeout) as resp:
            if resp.status != 200:
                return False
            data = json.loads(resp.read().decode("utf-8", errors="ignore"))
            return isinstance(data, dict) and "posts" in data and "snippets" in data
    except Exception:
        return False


def focus_career_hub_window() -> bool:
    """Windows 下查找当前标题包含 Career Hub 的浏览器窗口并置前。"""
    if sys.platform != "win32":
        return False
    try:
        user32 = ctypes.windll.user32
        found: list[int] = []
        WNDENUMPROC = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)

        def _cb(hwnd: int, _lparam: int) -> bool:
            if not user32.IsWindowVisible(hwnd):
                return True
            length = user32.GetWindowTextLengthW(hwnd)
            if length <= 0:
                return True
            buf = ctypes.create_unicode_buffer(length + 1)
            user32.GetWindowTextW(hwnd, buf, length + 1)
            title = buf.value.strip()
            low = title.lower()
            if ("career-hub" in low or "career hub" in low) and "tray" not in low and "local web" not in low:
                found.append(int(hwnd))
                return False
            return True

        user32.EnumWindows(WNDENUMPROC(_cb), 0)
        if not found:
            return False
        hwnd = found[0]
        if user32.IsIconic(hwnd):
            user32.ShowWindow(hwnd, 9)  # SW_RESTORE
        # 允许后台进程将目标窗口置前（Windows 前台锁兜底）
        fg = user32.GetForegroundWindow()
        fg_tid = user32.GetWindowThreadProcessId(fg, None) if fg else 0
        cur_tid = ctypes.windll.kernel32.GetCurrentThreadId()
        attached = False
        if fg_tid and fg_tid != cur_tid:
            attached = bool(user32.AttachThreadInput(cur_tid, fg_tid, True))
        try:
            user32.BringWindowToTop(hwnd)
            user32.SetForegroundWindow(hwnd)
        finally:
            if attached:
                user32.AttachThreadInput(cur_tid, fg_tid, False)
        return True
    except Exception:
        return False


def open_or_focus_tab(port: int, tab: str = "") -> str:
    """优先在已打开的 Career Hub 标签页内跳转并置前；没有已开标签页时再新开浏览器标签。

    返回 'reused'（复用已有标签页）或 'opened'（新开标签页）。
    """
    target_tab = (tab or "").strip().lower()
    if target_tab not in VALID_TABS:
        target_tab = "posts"
    try:
        body = json.dumps({"tab": target_tab}).encode("utf-8")
        req = urllib.request.Request(
            f"http://127.0.0.1:{port}/api/ui/navigate",
            data=body,
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with _NO_PROXY_OPENER.open(req, timeout=1.0) as resp:
            data = json.loads(resp.read().decode("utf-8", errors="ignore"))
            if int(data.get("delivered") or 0) > 0:
                focus_career_hub_window()
                return "reused"
    except Exception:
        pass
    webbrowser.open(build_url(port, target_tab))
    return "opened"


def wait_until_ready(
    port: int,
    server_thread: threading.Thread,
    timeout: float = 15.0,
    interval: float = 0.15,
) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if not server_thread.is_alive():
            return False
        if is_career_hub_running(port, timeout=0.5):
            return True
        time.sleep(interval)
    return False


def _ensure_stdio(log_path: Path) -> None:
    """pythonw.exe 无控制台模式下 sys.stdout / sys.stderr 为 None，重定向到日志文件防 uvicorn 崩溃。"""
    if sys.stdout is not None and sys.stderr is not None:
        return
    try:
        log_path.parent.mkdir(parents=True, exist_ok=True)
        fh = log_path.open("a", encoding="utf-8", buffering=1)
        if sys.stdout is None:
            sys.stdout = fh  # type: ignore[assignment]
        if sys.stderr is None:
            sys.stderr = fh  # type: ignore[assignment]
    except OSError:
        pass


def run_web(
    port: int = 8000,
    tab: str = "",
    open_browser: bool = True,
    enable_hotkey: bool = True,
    tray: bool = False,
) -> int:
    _ensure_stdio(SERVER_LOG_PATH)
    url = build_url(port, tab)

    # 1. 端口检测：已运行 Career Hub 则直接复用/打开浏览器；被其他程序占用则明确提示
    if is_career_hub_running(port):
        print(f"Career Hub 已在运行：{url}", flush=True)
        if open_browser:
            open_or_focus_tab(port, tab)
        return 0
    if is_port_open(port):
        print(f"端口 {port} 已被其他程序占用，请关闭占用进程或改用 --port 8001。", flush=True)
        return 1

    # 2. 后台线程启动 uvicorn
    import uvicorn

    config = uvicorn.Config("career_hub.web_api:app", host="127.0.0.1", port=port, log_level="warning")
    server = uvicorn.Server(config)
    server.install_signal_handlers = lambda: None  # 由主线程统一处理退出信号
    server_thread = threading.Thread(target=server.run, name="uvicorn-server", daemon=True)
    server_thread.start()

    if not wait_until_ready(port, server_thread, timeout=15.0):
        print("Web 服务启动超时或失败，请检查依赖（fastapi / uvicorn）与日志。", flush=True)
        server.should_exit = True
        return 1

    # 3. Windows 下默认同步启动全局快捷键 Ctrl+Alt+J
    hotkey: HotkeyListener | None = None
    if enable_hotkey and sys.platform == "win32":
        hotkey = HotkeyListener(port=port, show_startup_toast=False)
        if hotkey.start():
            print("全局快捷键已就绪：按 Ctrl+Alt+J 截屏识别投递", flush=True)
        else:
            print(f"提示：{hotkey.error}（Web 服务不受影响）", flush=True)

    # 4. 服务就绪后自动打开默认浏览器
    print(f"Career Hub 本地 Web 已启动：{url}", flush=True)
    if open_browser:
        webbrowser.open(url)

    def _trigger_capture() -> None:
        if hotkey is not None:
            hotkey.trigger_capture()
        else:
            temp = HotkeyListener(port=port, show_startup_toast=False)
            temp.trigger_capture()

    def _shutdown() -> None:
        if hotkey is not None:
            hotkey.stop()
        server.should_exit = True

    # 5. 托盘模式 or 前台等待模式
    if tray and tray_supported():
        print("系统托盘已启动：右键托盘图标可快速切换页面、截屏识别或退出。", flush=True)
        tray_app: TrayApp | None = None

        def _quit_from_tray() -> None:
            if tray_app is not None:
                tray_app.stop()

        actions = [
            TrayAction("打开 Career Hub", lambda: open_or_focus_tab(port, tab), default=True),
            TrayAction("投递追踪", lambda: open_or_focus_tab(port, "apps")),
            TrayAction("AI 对话", lambda: open_or_focus_tab(port, "chat")),
            TrayAction("职位推荐", lambda: open_or_focus_tab(port, "jobs")),
            TrayAction("-"),
            TrayAction("截屏识别投递 (Ctrl+Alt+J)", _trigger_capture),
            TrayAction("-"),
            TrayAction("退出", _quit_from_tray),
        ]
        tray_app = TrayApp(
            tooltip=f"Career Hub ({url})",
            actions=actions,
            on_activate=lambda: open_or_focus_tab(port, tab),
            on_quit=_shutdown,
        )
        try:
            tray_app.run()
        finally:
            _shutdown()
            server_thread.join(timeout=3.0)
        return 0

    if tray and not tray_supported():
        print("提示：系统托盘仅支持 Windows，已自动切换为前台终端模式。", flush=True)

    print("按 Ctrl+C 停止服务。", flush=True)
    try:
        while server_thread.is_alive():
            server_thread.join(timeout=0.5)
    except KeyboardInterrupt:
        print("\n正在停止 Career Hub…", flush=True)
    finally:
        _shutdown()
        server_thread.join(timeout=3.0)
    return 0
