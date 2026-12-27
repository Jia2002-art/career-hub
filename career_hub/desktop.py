"""本机可选桌面壳：把 Web 工作台装进一个原生窗口，无需打包分发。

- 已安装 pywebview 时：开独立桌面窗口加载 http://127.0.0.1:<port>/?tab=chat
- 未安装时：自动降级为系统默认浏览器，功能完全不受影响（跨平台）
- 系统级快捷键仍由 `python run.py hotkey` 独立提供，与本模块解耦
"""

from __future__ import annotations

import threading
import webbrowser

import uvicorn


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

    print("Career Hub 桌面模式：" + url)
    webview.create_window("Career Hub", url, width=1280, height=860, min_size=(960, 640))
    webview.start()
    server.should_exit = True
    return 0
