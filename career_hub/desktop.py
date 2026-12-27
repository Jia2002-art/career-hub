"""本机可选桌面壳：把 Web 工作台装进一个原生窗口，无需打包分发。

- 已安装 pywebview 时：开独立桌面窗口加载 http://127.0.0.1:<port>/?tab=chat
- 未安装时：自动降级为系统默认浏览器，功能完全不受影响（跨平台）
- 系统级快捷键仍由 `python run.py hotkey` 独立提供，与本模块解耦
"""

from __future__ import annotations

import ctypes
import sys
import threading
import time
import webbrowser
from pathlib import Path

import uvicorn

ICON_PATH = Path(__file__).resolve().parent / "assets" / "icon.ico"
WINDOW_TITLE = "Career Hub"
APP_ID = "CareerHub.Desktop"


def _set_app_id() -> None:
    """Windows 下让任务栏为本应用单独分组，而不是沿用 python.exe 的默认图标。"""
    if sys.platform != "win32":
        return
    try:
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(APP_ID)
    except Exception:
        pass


def _apply_window_icon(hwnd: int) -> None:
    if sys.platform != "win32" or not ICON_PATH.is_file():
        return
    user32 = ctypes.windll.user32
    user32.LoadImageW.argtypes = [ctypes.c_void_p, ctypes.c_wchar_p, ctypes.c_uint,
                                  ctypes.c_int, ctypes.c_int, ctypes.c_uint]
    user32.LoadImageW.restype = ctypes.c_void_p
    user32.SendMessageW.argtypes = [ctypes.c_void_p, ctypes.c_uint, ctypes.c_void_p, ctypes.c_void_p]
    user32.SendMessageW.restype = ctypes.c_void_p
    # IMAGE_ICON=1, LR_LOADFROMFILE=0x10；WM_SETICON=0x0080，ICON_BIG=1 / ICON_SMALL=0
    for wparam, size in ((1, 64), (0, 16)):
        hicon = user32.LoadImageW(None, str(ICON_PATH), 1, size, size, 0x10)
        if hicon:
            user32.SendMessageW(hwnd, 0x0080, wparam, hicon)


def _watch_icon() -> None:
    """窗口由 WebView 线程创建，轮询句柄后套上自定义图标。"""
    if sys.platform != "win32":
        return
    user32 = ctypes.windll.user32
    user32.FindWindowW.argtypes = [ctypes.c_wchar_p, ctypes.c_wchar_p]
    user32.FindWindowW.restype = ctypes.c_void_p
    for _ in range(150):
        hwnd = user32.FindWindowW(None, WINDOW_TITLE)
        if hwnd:
            _apply_window_icon(hwnd)
            return
        time.sleep(0.1)


def run_desktop(port: int = 8000, tab: str = "chat") -> int:
    url = f"http://127.0.0.1:{port}/?tab={tab}"
    config = uvicorn.Config("career_hub.web_api:app", host="127.0.0.1", port=port, log_level="warning")
    server = uvicorn.Server(config)
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()

    try:
        import webview  # type: ignore[import-not-found]
    except ImportError:
        print("未安装 pywebview，已降级为默认浏览器打开：" + url)
        print("如需独立桌面窗口：pip install pywebview")
        webbrowser.open(url)
        try:
            thread.join()
        except KeyboardInterrupt:
            server.should_exit = True
        return 0

    _set_app_id()
    print("Career Hub 桌面模式：" + url)
    # text_select=True：pywebview 默认禁用页面文本选择，会导致窗口内无法选中复制
    webview.create_window(WINDOW_TITLE, url, width=1280, height=860, min_size=(960, 640), text_select=True)
    threading.Thread(target=_watch_icon, daemon=True).start()
    webview.start()
    server.should_exit = True
    return 0
