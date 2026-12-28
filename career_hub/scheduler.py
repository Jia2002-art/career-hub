"""本地定时更新调度器（帖子库牛客低频采集 + 职位推荐自动拉取）。

设计原则：
- 零第三方依赖：使用标准库 threading.Event + 后台守护线程，每 15 秒检查一次到期任务
- 持久化配置与状态：写入 data/scheduler.json，重启后保留开关、频率、上次执行时间与结果，不重复刷接口
- 确定性安全护栏：
  - 帖子库（牛客）：间隔下限 30 分钟，单轮详情 ≤10 篇、总请求 ≤16 次、延迟 ≥2.0 秒，命中限流即停
  - 职位推荐：间隔下限 15 分钟，按已启用信息源逐个拉取（可选择是否包含腾讯文档源）
  - 防重入：同一任务正在执行时不会并发重入
"""

from __future__ import annotations

import json
import threading
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Callable

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_SCHEDULER_PATH = ROOT / "data" / "scheduler.json"

TASKS = ("posts", "jobs")


def _now() -> datetime:
    return datetime.now().replace(microsecond=0)


def _fmt(dt: datetime | None) -> str:
    return dt.isoformat(timespec="seconds") if dt else ""


def _parse_dt(text: str | None) -> datetime | None:
    if not text:
        return None
    try:
        return datetime.fromisoformat(text)
    except ValueError:
        return None


def _clamp_int(val: Any, lo: int, hi: int, default: int) -> int:
    try:
        n = int(val)
    except (TypeError, ValueError):
        return default
    return max(lo, min(hi, n))


def _clamp_float(val: Any, lo: float, hi: float, default: float) -> float:
    try:
        x = float(val)
    except (TypeError, ValueError):
        return default
    return max(lo, min(hi, x))


def _clean_queries(raw: Any) -> list[str]:
    if isinstance(raw, str):
        parts = [p.strip() for p in raw.replace("，", ",").replace("\n", ",").split(",")]
    elif isinstance(raw, list):
        parts = [str(p).strip() for p in raw]
    else:
        parts = []
    out: list[str] = []
    for p in parts:
        if p and p not in out:
            out.append(p[:60])
        if len(out) >= 3:
            break
    return out or ["后端 面经"]


def default_state() -> dict[str, dict[str, Any]]:
    return {
        "posts": {
            "enabled": False,
            "interval_minutes": 360,
            "queries": ["后端 面经"],
            "max_details": 6,
            "max_requests": 12,
            "delay": 2.0,
            "no_tag": False,
            "last_run_at": "",
            "last_status": "",
            "last_summary": "",
            "next_run_at": "",
        },
        "jobs": {
            "enabled": False,
            "interval_minutes": 180,
            "sync_docs": True,
            "last_run_at": "",
            "last_status": "",
            "last_summary": "",
            "next_run_at": "",
        },
    }


def sanitize_task_config(task: str, incoming: dict[str, Any], current: dict[str, Any]) -> dict[str, Any]:
    if task not in TASKS:
        raise ValueError(f"不支持的定时任务：{task}")
    merged = dict(current)
    if "enabled" in incoming:
        merged["enabled"] = bool(incoming["enabled"])
    if task == "posts":
        if "interval_minutes" in incoming:
            merged["interval_minutes"] = _clamp_int(incoming["interval_minutes"], 30, 10080, 360)
        if "queries" in incoming:
            merged["queries"] = _clean_queries(incoming["queries"])
        if "max_details" in incoming:
            merged["max_details"] = _clamp_int(incoming["max_details"], 1, 10, 6)
        if "max_requests" in incoming:
            merged["max_requests"] = _clamp_int(incoming["max_requests"], 1, 16, 12)
        if "delay" in incoming:
            merged["delay"] = _clamp_float(incoming["delay"], 2.0, 10.0, 2.0)
        if "no_tag" in incoming:
            merged["no_tag"] = bool(incoming["no_tag"])
    else:
        if "interval_minutes" in incoming:
            merged["interval_minutes"] = _clamp_int(incoming["interval_minutes"], 15, 10080, 180)
        if "sync_docs" in incoming:
            merged["sync_docs"] = bool(incoming["sync_docs"])
    return merged


class AutoUpdateScheduler:
    """管理帖子库与职位推荐的定时更新任务。"""

    def __init__(
        self,
        config_path: Path = DEFAULT_SCHEDULER_PATH,
        runners: dict[str, Callable[[dict[str, Any]], dict[str, Any]]] | None = None,
        tick_seconds: float = 15.0,
    ):
        self.config_path = Path(config_path)
        self.runners = dict(runners or {})
        self.tick_seconds = max(0.05, float(tick_seconds))
        self._lock = threading.RLock()
        self._running: dict[str, bool] = {t: False for t in TASKS}
        self._stop_event = threading.Event()
        self._thread: threading.Thread | None = None
        self._state = self._load()

    def _load(self) -> dict[str, dict[str, Any]]:
        base = default_state()
        if not self.config_path.is_file():
            return base
        try:
            raw = json.loads(self.config_path.read_text(encoding="utf-8"))
        except Exception:
            return base
        if not isinstance(raw, dict):
            return base
        for task in TASKS:
            if isinstance(raw.get(task), dict):
                saved = raw[task]
                base[task] = sanitize_task_config(task, saved, base[task])
                for k in ("last_run_at", "last_status", "last_summary", "next_run_at"):
                    if isinstance(saved.get(k), str):
                        base[task][k] = saved[k]
                if base[task]["enabled"] and not base[task]["next_run_at"]:
                    base[task]["next_run_at"] = self._compute_next_run(base[task])
                if not base[task]["enabled"]:
                    base[task]["next_run_at"] = ""
        return base

    def _save(self) -> None:
        self.config_path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.config_path.with_suffix(".tmp")
        tmp.write_text(json.dumps(self._state, ensure_ascii=False, indent=2), encoding="utf-8")
        tmp.replace(self.config_path)

    @staticmethod
    def _compute_next_run(cfg: dict[str, Any], base_time: datetime | None = None) -> str:
        if not cfg.get("enabled"):
            return ""
        now = base_time or _now()
        interval = timedelta(minutes=int(cfg.get("interval_minutes") or 180))
        last_dt = _parse_dt(cfg.get("last_run_at"))
        if last_dt is not None:
            candidate = last_dt + interval
            if candidate > now:
                return _fmt(candidate)
        return _fmt(now + interval)

    def get_all(self) -> dict[str, dict[str, Any]]:
        with self._lock:
            return {
                task: {**dict(self._state[task]), "running": self._running[task]}
                for task in TASKS
            }

    def get_task(self, task: str) -> dict[str, Any]:
        if task not in TASKS:
            raise ValueError(f"不支持的定时任务：{task}")
        with self._lock:
            return {**dict(self._state[task]), "running": self._running[task]}

    def update(self, task: str, payload: dict[str, Any]) -> dict[str, Any]:
        if task not in TASKS:
            raise ValueError(f"不支持的定时任务：{task}")
        with self._lock:
            updated = sanitize_task_config(task, payload, self._state[task])
            if updated["enabled"]:
                updated["next_run_at"] = self._compute_next_run(updated)
            else:
                updated["next_run_at"] = ""
            self._state[task] = updated
            self._save()
            return {**dict(updated), "running": self._running[task]}

    def run_now(self, task: str) -> dict[str, Any]:
        if task not in TASKS:
            raise ValueError(f"不支持的定时任务：{task}")
        with self._lock:
            if self._running[task]:
                raise RuntimeError("该任务正在执行中，请稍候再试")
            self._running[task] = True
            cfg = dict(self._state[task])

        status = "ok"
        summary = ""
        try:
            runner = self.runners.get(task)
            if runner is None:
                status = "skipped"
                summary = "未注册执行器"
            else:
                result = runner(cfg) or {}
                status = str(result.get("status") or "ok")
                summary = str(result.get("summary") or "执行完成")
        except Exception as exc:  # noqa: BLE001
            status = "error"
            summary = f"执行失败：{exc}"
        finally:
            finished_at = _now()
            with self._lock:
                cur = self._state[task]
                cur["last_run_at"] = _fmt(finished_at)
                cur["last_status"] = status
                cur["last_summary"] = summary[:300]
                if cur["enabled"]:
                    cur["next_run_at"] = _fmt(
                        finished_at + timedelta(minutes=int(cur["interval_minutes"]))
                    )
                else:
                    cur["next_run_at"] = ""
                self._running[task] = False
                self._save()
                snapshot = {**dict(cur), "running": False}
        return snapshot

    def check_due(self, now: datetime | None = None) -> list[str]:
        """检查到期任务并在后台线程触发，返回本次触发的任务名列表。"""
        current = now or _now()
        due: list[str] = []
        with self._lock:
            for task in TASKS:
                cfg = self._state[task]
                if not cfg.get("enabled") or self._running[task]:
                    continue
                next_dt = _parse_dt(cfg.get("next_run_at"))
                if next_dt is None:
                    cfg["next_run_at"] = self._compute_next_run(cfg, base_time=current)
                    self._save()
                    continue
                if current >= next_dt:
                    due.append(task)
        for task in due:
            threading.Thread(
                target=self._run_safe, args=(task,), name=f"sched-{task}", daemon=True
            ).start()
        return due

    def _run_safe(self, task: str) -> None:
        try:
            self.run_now(task)
        except RuntimeError:
            pass

    def start(self) -> None:
        if self._thread and self._thread.is_alive():
            return
        self._stop_event.clear()
        self._thread = threading.Thread(target=self._loop, name="career-hub-scheduler", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop_event.set()
        if self._thread and self._thread.is_alive():
            self._thread.join(timeout=2.0)

    def _loop(self) -> None:
        while not self._stop_event.wait(self.tick_seconds):
            try:
                self.check_due()
            except Exception:
                pass
