"""内置投递浏览器：由应用托管的 Edge 窗口（Playwright 持久化上下文）。

为什么不用 iframe 嵌进工作台：
- 多数招聘站点带 X-Frame-Options / CSP frame-ancestors，iframe 直接白屏；
- 即使能显示，跨域 iframe 也无法注入脚本，后续「自动填表」做不了。

本模块的做法：
- 点击「去投递」时由后端拉起一个独立浏览器窗口（优先系统 Edge，其次 Playwright 自带 Chromium）；
- 使用专用用户目录 `data/apply_profile` 保存登录态，不读取你日常浏览器的 Cookie；
- 浏览器在独立守护线程里运行，所有页面操作走同一线程（Playwright 同步 API 的线程约束）；
- 按 job_id 记住对应页面，后续自动填表 / 上传简历 / 检测提交结果直接复用该会话。
"""

from __future__ import annotations

import queue
import sys
import threading
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_PROFILE_DIR = ROOT / "data" / "apply_profile"

EDGE_CANDIDATES = (
    "C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe",
    "C:/Program Files/Microsoft/Edge/Application/msedge.exe",
    "/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge",
    "/usr/bin/microsoft-edge",
    "/usr/bin/google-chrome",
)


class BrowserUnavailable(RuntimeError):
    """Playwright 未安装或浏览器无法启动时抛出。"""


def _find_browser_executable() -> str | None:
    for path in EDGE_CANDIDATES:
        if Path(path).is_file():
            return path
    return None


class ApplyBrowser:
    """单例式浏览器控制器：open() 打开招聘页，status() 查看窗口，close() 关闭。"""

    def __init__(self, profile_dir: Path | None = None) -> None:
        self.profile_dir = Path(profile_dir or DEFAULT_PROFILE_DIR)
        self._queue: queue.Queue[tuple[str, dict[str, Any], queue.Queue]] = queue.Queue()
        self._thread: threading.Thread | None = None
        self._lock = threading.Lock()
        self._pw: Any = None
        self._ctx: Any = None
        self._pages: dict[str, Any] = {}

    # ---------- 线程调度 ----------
    def _ensure_thread(self) -> None:
        with self._lock:
            if self._thread and self._thread.is_alive():
                return
            self._thread = threading.Thread(target=self._run, name="apply-browser", daemon=True)
            self._thread.start()

    def _call(self, cmd: str, payload: dict[str, Any] | None = None, timeout: float = 90.0) -> Any:
        self._ensure_thread()
        reply: queue.Queue = queue.Queue(maxsize=1)
        self._queue.put((cmd, payload or {}, reply))
        try:
            ok, result = reply.get(timeout=timeout)
        except queue.Empty as exc:
            raise BrowserUnavailable("内置浏览器响应超时，请稍后重试") from exc
        if not ok:
            raise result
        return result

    def _run(self) -> None:
        while True:
            cmd, payload, reply = self._queue.get()
            try:
                if cmd == "open":
                    reply.put((True, self._open_task(payload.get("url", ""), payload.get("job_id", ""))))
                elif cmd == "status":
                    reply.put((True, self._status_task()))
                elif cmd == "close":
                    reply.put((True, self._close_task()))
                elif cmd == "stop":
                    self._close_task()
                    reply.put((True, None))
                    return
                else:
                    reply.put((True, None))
            except Exception as exc:  # 交回调用线程按类型映射 HTTP 状态
                reply.put((False, exc))

    # ---------- 公开接口 ----------
    def open(self, url: str, job_id: str = "") -> dict[str, Any]:
        """在受控浏览器窗口打开招聘页（新标签页），返回最终 URL / 标题。"""
        url = (url or "").strip()
        if not url:
            raise ValueError("缺少招聘链接")
        return self._call("open", {"url": url, "job_id": job_id}, timeout=90.0)

    def status(self) -> dict[str, Any]:
        """当前受控窗口是否打开及页面列表；未启动时不拉起浏览器。"""
        if self._thread is None or not self._thread.is_alive():
            return {"running": False, "pages": []}
        try:
            return self._call("status", timeout=10.0)
        except Exception:
            return {"running": False, "pages": []}

    def close(self) -> dict[str, Any]:
        if self._thread is None or not self._thread.is_alive():
            return {"closed": True}
        try:
            return self._call("close", timeout=15.0)
        except Exception:
            return {"closed": False}

    # ---------- 以下方法只在该守护线程内执行 ----------
    def _ensure_context(self) -> Any:
        if self._ctx is not None:
            try:
                if list(self._ctx.pages):
                    return self._ctx
            except Exception:
                pass
            # 用户把窗口关了：清理旧上下文后重新拉起
            try:
                self._ctx.close()
            except Exception:
                pass
            self._ctx = None
            self._pages.clear()
        try:
            from playwright.sync_api import sync_playwright  # type: ignore[import-not-found]
        except ImportError as exc:
            raise BrowserUnavailable("内置浏览器需要安装 Playwright：pip install playwright") from exc
        if self._pw is None:
            self._pw = sync_playwright().start()
        self.profile_dir.mkdir(parents=True, exist_ok=True)
        kwargs: dict[str, Any] = {
            "user_data_dir": str(self.profile_dir),
            "headless": False,
            "args": ["--no-first-run", "--disable-gpu", "--start-maximized"],
            "no_viewport": True,
        }
        exe = _find_browser_executable()
        if exe:
            kwargs["executable_path"] = exe
        try:
            self._ctx = self._pw.chromium.launch_persistent_context(**kwargs)
        except Exception as exc:
            raise BrowserUnavailable(f"无法启动内置浏览器：{exc}") from exc
        return self._ctx

    def _open_task(self, url: str, job_id: str) -> dict[str, Any]:
        ctx = self._ensure_context()
        page = None
        for p in list(ctx.pages):
            try:
                if p.url in ("", "about:blank"):
                    page = p
                    break
            except Exception:
                continue
        if page is None:
            page = ctx.new_page()
        try:
            page.goto(url, wait_until="domcontentloaded", timeout=45000)
        except Exception as exc:
            try:
                if page.url in ("", "about:blank"):
                    page.close()
            except Exception:
                pass
            raise RuntimeError(f"打开招聘页失败：{exc}") from exc
        try:
            page.bring_to_front()
        except Exception:
            pass
        if job_id:
            self._pages[job_id] = page
        title = ""
        try:
            title = page.title()
        except Exception:
            pass
        return {"url": page.url, "title": title, "pages": len(ctx.pages)}

    def _status_task(self) -> dict[str, Any]:
        if self._ctx is None:
            return {"running": False, "pages": []}
        try:
            pages = [{"url": p.url, "title": p.title()} for p in self._ctx.pages]
        except Exception:
            return {"running": False, "pages": []}
        return {"running": bool(pages), "pages": pages}

    def _close_task(self) -> dict[str, Any]:
        if self._ctx is not None:
            try:
                self._ctx.close()
            except Exception:
                pass
            self._ctx = None
        if self._pw is not None:
            try:
                self._pw.stop()
            except Exception:
                pass
            self._pw = None
        self._pages.clear()
        return {"closed": True}


_default_browser = ApplyBrowser()


def get_apply_browser() -> ApplyBrowser:
    return _default_browser
