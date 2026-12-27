"""桌面小提示窗（右下角、置顶、无边框、自动消失）。

快捷键进程截屏/识别时用它反馈进度与结果，免去切回网页才知道有没有成功。
所有 Tk 调用都在自己的守护线程里；没有 tkinter（或创建失败）时静默降级，只保留控制台输出。
"""

from __future__ import annotations

import os
import queue
import threading
from typing import Callable

KIND_ACCENT = {
    "busy": "#3b82f6",
    "info": "#3b82f6",
    "ok": "#22c55e",
    "warn": "#f59e0b",
    "err": "#ef4444",
}

BG = "#111827"
FG_TITLE = "#f9fafb"
FG_BODY = "#cbd5e1"
FG_HINT = "#94a3b8"
FONT = "Microsoft YaHei UI"


class Toaster:
    """线程安全的右下角提示窗。show() 可在任意线程调用。"""

    def __init__(self, on_click: Callable[[], None] | None = None, width: int = 360):
        self._queue: queue.Queue = queue.Queue()
        self._on_click = on_click
        self._width = width
        self._ok = False
        try:
            import tkinter  # noqa: F401
        except Exception:  # pragma: no cover - 环境相关
            return
        t = threading.Thread(target=self._run, name="toast-ui", daemon=True)
        t.start()
        self._ok = True

    # ---- 对外接口 -------------------------------------------------------
    def show(self, title: str, detail: str = "", kind: str = "info", ttl: float = 6.0,
             clickable: bool = False) -> None:
        """kind: busy / ok / warn / err；ttl<=0 表示一直停留，直到下一条消息替换。"""
        if not self._ok:
            return
        self._queue.put({
            "title": title, "detail": detail, "kind": kind if kind in KIND_ACCENT else "busy",
            "ttl": float(ttl), "clickable": bool(clickable),
        })

    def close(self) -> None:
        if self._ok:
            self._queue.put(None)

    # ---- UI 线程 --------------------------------------------------------
    def _run(self) -> None:  # pragma: no cover - GUI
        try:
            import tkinter as tk
        except Exception:
            self._ok = False
            return
        try:
            root = tk.Tk()
        except Exception:
            self._ok = False
            return
        root.withdraw()
        root.overrideredirect(True)
        try:
            root.attributes("-topmost", True)
            root.attributes("-alpha", 0.96)
        except Exception:
            pass

        accent = tk.Frame(root, bg=KIND_ACCENT["busy"], width=4)
        accent.pack(side="left", fill="y")
        inner = tk.Frame(root, bg=BG, padx=14, pady=10)
        inner.pack(side="left", fill="both", expand=True)
        wrap = self._width - 4 - 28
        title_lbl = tk.Label(inner, text="", bg=BG, fg=FG_TITLE, font=(FONT, 10, "bold"),
                             anchor="w", justify="left", wraplength=wrap)
        title_lbl.pack(fill="x")
        body_lbl = tk.Label(inner, text="", bg=BG, fg=FG_BODY, font=(FONT, 9),
                            anchor="w", justify="left", wraplength=wrap)
        hint_lbl = tk.Label(inner, text="点击打开「投递追踪」", bg=BG, fg=FG_HINT, font=(FONT, 8),
                            anchor="w", justify="left")

        state: dict = {"hide_job": None, "clickable": False}

        def do_hide() -> None:
            state["hide_job"] = None
            root.withdraw()

        def on_click(_event=None) -> None:
            if state["clickable"] and self._on_click:
                try:
                    self._on_click()
                except Exception:
                    pass
                do_hide()

        for w in (root, accent, inner, title_lbl, body_lbl, hint_lbl):
            w.bind("<Button-1>", on_click)

        def apply(msg: dict) -> None:
            if state["hide_job"] is not None:
                try:
                    root.after_cancel(state["hide_job"])
                except Exception:
                    pass
                state["hide_job"] = None
            accent.configure(bg=KIND_ACCENT.get(msg["kind"], KIND_ACCENT["busy"]))
            title_lbl.configure(text=msg["title"])
            body_lbl.configure(text=msg["detail"])
            if msg["detail"]:
                body_lbl.pack(fill="x", pady=(2, 0))
            state["clickable"] = msg["clickable"]
            if msg["clickable"]:
                hint_lbl.pack(fill="x", pady=(6, 0))
            else:
                hint_lbl.pack_forget()
            # 窗口隐藏（withdrawn）时 Tk 不会为新文字重算布局，直接量 reqwidth 会拿到过期尺寸
            # （表现为文字被截断）。先以全透明显示，量完尺寸并定位后再恢复不透明度。
            fresh = not root.winfo_viewable()
            if fresh:
                root.attributes("-alpha", 0.0)
                root.deiconify()
            root.update_idletasks()
            w = max(root.winfo_reqwidth(), 220)
            h = root.winfo_reqheight()
            sw, sh = root.winfo_screenwidth(), root.winfo_screenheight()
            x = max(0, sw - w - 24)
            y = max(0, sh - h - 80)  # 留出任务栏
            root.geometry(f"{w}x{h}+{x}+{y}")
            root.update_idletasks()
            if fresh:
                root.attributes("-alpha", 0.96)
            if os.environ.get("CAREER_HUB_TOAST_DEBUG"):
                print(f"[toast] req={root.winfo_reqwidth()}x{root.winfo_reqheight()} "
                      f"w={w} screen={sw}x{sh} geo={root.geometry()}", flush=True)
            try:
                root.lift()
                root.attributes("-topmost", True)
            except Exception:
                pass
            if msg["ttl"] > 0:
                state["hide_job"] = root.after(int(msg["ttl"] * 1000), do_hide)

        def poll() -> None:
            try:
                while True:
                    msg = self._queue.get_nowait()
                    if msg is None:
                        # 不 destroy：Tk 解释器在非主线程销毁会在进程退出时触发
                        # "Tcl_AsyncDelete: async handler deleted by the wrong thread"
                        root.withdraw()
                        root.quit()
                        return
                    apply(msg)
            except queue.Empty:
                pass
            root.after(80, poll)

        root.after(80, poll)
        root.mainloop()
