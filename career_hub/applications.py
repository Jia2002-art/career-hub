"""投递追踪：秋招/春招/实习投递流程记录、阶段事件、漏斗统计与规则化调整建议。

设计要点：
- 阶段固定为 7 个里程碑：投递 → 初筛通过 → 笔试 → 一面 → 二面 → 终面 → Offer；
  允许跳级（如免笔试直接进一面），漏斗按「最高到达阶段」折算。
- 阶段事件表留痕：推进一阶段记一条 passed，挂了记一条 failed（发生在当前待评的下一阶段），
  每条带日期，历史可追溯；取消「未通过」会清掉 failed 事件。
- 投递时绑定当时使用的（简历 id + 版本号），简历之后升版不影响历史统计；
  版本只能引用，不能修改简历库内容。
- 截屏/OCR 生成的记录先落为草稿（needs_review=1），确认后才计入统计。
"""

from __future__ import annotations

import csv
import io
import sqlite3
import uuid
from contextlib import contextmanager
from datetime import date, datetime
from pathlib import Path
from typing import Any

from .resume_store import ResumeStore

STAGES: list[tuple[str, str]] = [
    ("applied", "投递"),
    ("screening", "初筛通过"),
    ("written", "笔试"),
    ("interview1", "一面"),
    ("interview2", "二面"),
    ("final", "终面/HR面"),
    ("offer", "Offer"),
]
STAGE_KEYS = [k for k, _ in STAGES]
STAGE_LABELS = dict(STAGES)
STAGE_INDEX = {k: i for i, k in enumerate(STAGE_KEYS)}
OFFER_IDX = STAGE_INDEX["offer"]
# 未通过时用的阶段短名（避免「初筛通过未通过」这种别扭文案）
FAIL_LABELS = {
    "screening": "初筛",
    "written": "笔试",
    "interview1": "一面",
    "interview2": "二面",
    "final": "终面/HR面",
    "offer": "Offer",
}

def _reach_idx(rec: dict[str, Any]) -> int:
    """记录「够到」的最远阶段：已通过阶段与待参加邀约阶段取较大者（用于漏斗/进面统计）。"""
    idx = STAGE_INDEX.get(rec.get("highest_stage") or "applied", 0)
    inv = rec.get("invited_stage") or ""
    if inv in STAGE_INDEX:
        idx = max(idx, STAGE_INDEX[inv])
    return idx


OUTCOME_LABELS = {
    "": "进行中",
    "offer": "已拿 Offer",
    "rejected": "未通过",
    "withdrawn": "已放弃",
}
OUTCOME_ALIASES = {
    "": "",
    "进行中": "",
    "active": "",
    "已拿 offer": "offer",
    "已拿offer": "offer",
    "offer": "offer",
    "未通过": "rejected",
    "已拒": "rejected",
    "rejected": "rejected",
    "已放弃": "withdrawn",
    "放弃": "withdrawn",
    "withdrawn": "withdrawn",
}

CHANNELS = ["官网", "内推", "BOSS直聘", "牛客", "实习僧", "猎聘", "智联招聘", "前程无忧", "拉勾", "其他"]

STAGE_ADVICE: dict[str, list[str]] = {
    "screening": [
        "用「按风格生成」针对目标岗位重出一版，再用「简历诊断」把高危项改掉",
        "对比初筛通过率高的版本与低版本的 diff，只保留能提升岗位匹配度的改动",
        "不同岗位方向用不同版本投递，别用一版简历投所有方向",
    ],
    "written": [
        "按目标公司刷对应笔试题型（牛客题库可按公司/岗位筛）",
        "记录每次笔试的题型、题量与时长，避免重复踩坑",
    ],
    "interview1": [
        "按岗位用帖子库面经准备一面高频题，每个项目准备 2 分钟能讲清的版本",
        "把简历上每条量化指标的统计口径背熟，面试官一定会追问数字来源",
    ],
    "interview2": [
        "准备项目深挖与架构取舍题：为什么这么做、有没有别的方案、瓶颈在哪",
        "用模拟面试复盘自己的回答节奏，单题控制在 2 分钟内讲完重点",
    ],
    "final": [
        "终面/HR 面准备：求职动机、稳定性、职业规划、薪资期望与理由",
        "提前了解部门业务，准备 2–3 个有质量的反问",
    ],
    "offer": [
        "比较 Offer 时按薪资/成长/城市/团队做表，别只看总包数字",
    ],
}

SCHEMA = """
CREATE TABLE IF NOT EXISTS applications (
    id TEXT PRIMARY KEY,
    company TEXT NOT NULL DEFAULT '',
    position TEXT NOT NULL DEFAULT '',
    channel TEXT NOT NULL DEFAULT '',
    applied_at TEXT NOT NULL DEFAULT '',
    resume_id TEXT NOT NULL DEFAULT '',
    resume_version INTEGER,
    outcome TEXT NOT NULL DEFAULT '',
    note TEXT NOT NULL DEFAULT '',
    url TEXT NOT NULL DEFAULT '',
    source TEXT NOT NULL DEFAULT 'manual',
    needs_review INTEGER NOT NULL DEFAULT 0,
    ocr_text TEXT NOT NULL DEFAULT '',
    kind TEXT NOT NULL DEFAULT 'new',
    signal_action TEXT NOT NULL DEFAULT '',
    signal_stage TEXT NOT NULL DEFAULT '',
    signal_label TEXT NOT NULL DEFAULT '',
    created_at TEXT,
    updated_at TEXT
);
CREATE TABLE IF NOT EXISTS application_events (
    id TEXT PRIMARY KEY,
    application_id TEXT NOT NULL,
    stage TEXT NOT NULL,
    result TEXT NOT NULL DEFAULT 'passed',
    happened_at TEXT NOT NULL DEFAULT '',
    note TEXT NOT NULL DEFAULT '',
    created_at TEXT
);
CREATE INDEX IF NOT EXISTS idx_app_events ON application_events(application_id);
"""


def _now() -> str:
    return datetime.now().isoformat(timespec="seconds")


def _today() -> str:
    return date.today().isoformat()


def _rate(num: int, den: int) -> float:
    return round(num / den, 3) if den else 0.0


def _pct(rate: float) -> str:
    return f"{round(rate * 100)}%"


def _norm_date(value: Any, default: str = "") -> str:
    text = str(value or "").strip()
    if not text:
        return default
    text = text.replace("/", "-").replace(".", "-").replace("年", "-").replace("月", "-").replace("日", "")
    parts = [p for p in text.split("-") if p.strip()]
    if len(parts) >= 3:
        try:
            return date(int(parts[0]), int(parts[1]), int(parts[2])).isoformat()
        except (ValueError, TypeError):
            pass
    return default


def _norm_outcome(value: str) -> str:
    key = str(value or "").strip().lower()
    return OUTCOME_ALIASES.get(key, "")


def _fmt_events_for_csv(events: list[dict[str, Any]]) -> str:
    return "; ".join(
        f"{e['stage']}={e['result']}@{e['happened_at'] or ''}"
        for e in sorted(events, key=lambda e: (e.get("happened_at") or "", STAGE_INDEX.get(e["stage"], 0)))
    )


class ApplicationStore:
    """投递记录与阶段事件（SQLite，默认与简历库同文件）。"""

    def __init__(self, db_path: Path, resumes: ResumeStore | None = None) -> None:
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self.resumes = resumes
        with self._connection() as conn:
            conn.executescript(SCHEMA)
            # 旧库迁移：草稿可能是「已有投递的状态更新」而不是新投递
            cols = {r["name"] for r in conn.execute("PRAGMA table_info(applications)")}
            for col, ddl in (
                ("kind", "TEXT NOT NULL DEFAULT 'new'"),
                ("signal_action", "TEXT NOT NULL DEFAULT ''"),
                ("signal_stage", "TEXT NOT NULL DEFAULT ''"),
                ("signal_label", "TEXT NOT NULL DEFAULT ''"),
            ):
                if col not in cols:
                    conn.execute(f"ALTER TABLE applications ADD COLUMN {col} {ddl}")

    @contextmanager
    def _connection(self):
        conn = sqlite3.connect(self.db_path)
        conn.row_factory = sqlite3.Row
        try:
            with conn:
                yield conn
        finally:
            conn.close()

    # ---------- 简历信息（用于展示标签与版本备注） ----------
    def _resume_info(self) -> dict[str, dict[str, Any]]:
        info: dict[str, dict[str, Any]] = {}
        if not self.resumes:
            return info
        for r in self.resumes.list_resumes():
            detail = self.resumes.get_resume(r["id"]) or r
            versions = {
                int(v["version"]): {"note": v.get("note", ""), "created_at": v.get("created_at", "")}
                for v in detail.get("versions", [])
            }
            info[r["id"]] = {
                "title": r.get("title") or "未命名简历",
                "target_role": r.get("target_role") or "",
                "current_version": int(r.get("current_version") or 1),
                "versions": versions,
            }
        return info

    def _version_label(self, resume_id: str, version: int | None, info: dict[str, dict[str, Any]]) -> str:
        if not resume_id:
            return "未绑定简历版本"
        meta = info.get(resume_id)
        if not meta:
            return f"简历 {resume_id[:6]} · v{version}" if version else "简历（已删除）"
        if version:
            return f"{meta['title']} v{version}"
        return f"{meta['title']}（未指定版本）"

    def _resolve_default_version(self, resume_id: str, version: int | None) -> int | None:
        if version:
            return int(version)
        if resume_id and self.resumes:
            r = self.resumes.get_resume(resume_id, include_versions=False)
            if r and r.get("current_version"):
                return int(r["current_version"])
        return None

    # ---------- 内部：读取与修饰 ----------
    def _events_for(self, conn: sqlite3.Connection, app_id: str) -> list[dict[str, Any]]:
        rows = conn.execute(
            "SELECT id, stage, result, happened_at, note FROM application_events "
            "WHERE application_id = ? ORDER BY happened_at, created_at, rowid",
            (app_id,),
        ).fetchall()
        events = [dict(r) for r in rows]
        events.sort(key=lambda e: (e.get("happened_at") or "", STAGE_INDEX.get(e["stage"], 0)))
        return events

    def _decorate(self, row: dict[str, Any], events: list[dict[str, Any]],
                  info: dict[str, dict[str, Any]]) -> dict[str, Any]:
        rec = dict(row)
        rec["needs_review"] = bool(rec.get("needs_review"))
        rec["kind"] = rec.get("kind") or "new"
        rec["signal_action"] = rec.get("signal_action") or ""
        rec["signal_stage"] = rec.get("signal_stage") or ""
        rec["signal_label"] = rec.get("signal_label") or ""
        rec["events"] = events
        passed = [e["stage"] for e in events if e["result"] == "passed" and e["stage"] in STAGE_INDEX]
        if "applied" not in passed:
            passed.append("applied")
        highest = max(passed, key=lambda s: STAGE_INDEX[s])
        hi = STAGE_INDEX[highest]
        # 待参加的邀约（result='invited'）：只记「约了哪一轮、什么时候」，不算通过，不影响 highest_stage
        invited = [
            e for e in events
            if e["result"] == "invited" and e["stage"] in STAGE_INDEX and STAGE_INDEX[e["stage"]] > hi
        ]
        pending_invite = max(
            invited,
            key=lambda e: (STAGE_INDEX[e["stage"]], e.get("happened_at") or "", e.get("created_at") or ""),
        ) if invited else None
        failed = [e for e in events if e["result"] == "failed" and e["stage"] in STAGE_INDEX]
        failed_event = failed[-1] if failed else None
        outcome = rec.get("outcome") or ""
        next_stage = STAGE_KEYS[hi + 1] if hi + 1 < len(STAGE_KEYS) else ""
        if pending_invite and outcome == "":
            next_stage = pending_invite["stage"]

        rec["outcome"] = outcome
        rec["outcome_label"] = OUTCOME_LABELS.get(outcome, "进行中")
        rec["highest_stage"] = highest
        rec["highest_stage_label"] = STAGE_LABELS[highest]
        rec["invited_stage"] = pending_invite["stage"] if pending_invite else ""
        rec["invited_label"] = (
            (pending_invite.get("note") or f"{STAGE_LABELS[pending_invite['stage']]}邀约")
            if pending_invite else ""
        )
        rec["next_stage"] = next_stage
        rec["next_stage_label"] = STAGE_LABELS.get(next_stage, "")
        rec["failed_stage"] = failed_event["stage"] if failed_event else ""
        rec["failed_stage_label"] = STAGE_LABELS.get(failed_event["stage"], "") if failed_event else ""
        rec["resume_title"] = info.get(rec.get("resume_id", ""), {}).get("title", "")
        rec["resume_label"] = self._version_label(
            rec.get("resume_id", ""), rec.get("resume_version"), info
        )

        # 最后一次有动静的日期 → 停滞天数
        dates = [e.get("happened_at") or "" for e in events] + [rec.get("applied_at") or ""]
        last = max([d for d in dates if d] or [""])
        rec["last_activity"] = last
        rec["days_since_last"] = 0
        if last:
            try:
                rec["days_since_last"] = max(0, (date.today() - date.fromisoformat(last)).days)
            except ValueError:
                pass
        rec["stale"] = bool(outcome == "" and hi < OFFER_IDX and rec["days_since_last"] >= 14)

        # 状态文案
        fail_short = FAIL_LABELS.get(rec["failed_stage"], rec["failed_stage_label"]) if rec["failed_stage"] else ""
        if outcome == "offer":
            rec["status_label"] = "已拿 Offer"
        elif outcome == "rejected":
            rec["status_label"] = f"{fail_short}未通过" if fail_short else "未通过"
        elif outcome == "withdrawn":
            rec["status_label"] = "已放弃"
        else:
            rec["status_label"] = "进行中"
        if outcome == "rejected" and fail_short:
            rec["stage_text"] = f"{fail_short}未通过（此前最高：{rec['highest_stage_label']}）"
        elif outcome == "withdrawn":
            rec["stage_text"] = f"已放弃（曾到 {rec['highest_stage_label']}）"
        elif outcome == "offer":
            rec["stage_text"] = "已拿 Offer"
        elif pending_invite:
            rec["stage_text"] = f"{rec['highest_stage_label']} → {rec['invited_label']}"
        elif next_stage:
            rec["stage_text"] = f"{rec['highest_stage_label']} → 待{rec['next_stage_label']}"
        else:
            rec["stage_text"] = rec["highest_stage_label"]
        return rec

    def _find_match(self, company: str, position: str,
                    apps: list[dict[str, Any]]) -> dict[str, Any] | None:
        """为「状态更新草稿」找对应的已有投递：同公司（允许包含关系）+ 岗位兼容，进行中优先、最近投递优先。"""
        company = (company or "").strip()
        if not company:
            return None
        pos = (position or "").strip().lower()
        cands: list[dict[str, Any]] = []
        for rec in apps:
            other_co = (rec.get("company") or "").strip()
            if not other_co:
                continue
            if other_co != company and not (
                len(other_co) >= 2 and len(company) >= 2 and (other_co in company or company in other_co)
            ):
                continue
            other_pos = (rec.get("position") or "").strip().lower()
            if pos and other_pos and pos not in other_pos and other_pos not in pos:
                continue
            cands.append(rec)
        if not cands:
            return None
        cands.sort(key=lambda r: (r.get("applied_at") or "", r.get("created_at") or ""), reverse=True)
        cands.sort(key=lambda r: 0 if r.get("outcome", "") == "" else 1)
        return cands[0]

    def _build_proposal(self, rec: dict[str, Any], apps: list[dict[str, Any]]) -> dict[str, Any]:
        """状态更新草稿的「建议动作」：匹配已有投递，判断能否推进/记邀约/未通过；匹配不到则建议自动新建并应用。"""
        action = (rec.get("signal_action") or "").strip()
        stage = (rec.get("signal_stage") or "").strip()
        match = self._find_match(rec.get("company", ""), rec.get("position", ""), apps)
        out: dict[str, Any] = {
            "action": action, "stage": stage, "label": rec.get("signal_label") or "",
            "possible": False, "reason": "", "text": "", "matched": None,
            "will_create": False,
        }
        if match:
            out["matched"] = {
                "id": match["id"], "company": match["company"], "position": match["position"],
                "applied_at": match["applied_at"], "stage_text": match["stage_text"],
                "highest_stage": match["highest_stage"],
                "highest_stage_label": match["highest_stage_label"],
                "invited_stage": match.get("invited_stage") or "",
                "invited_label": match.get("invited_label") or "",
                "status_label": match["status_label"], "outcome": match["outcome"],
            }
        if not action:
            out["reason"] = "未指定更新动作，确认前请选择「记录邀约」「推进阶段」或「标记未通过」"
            return out

        def _who(r: dict[str, Any]) -> str:
            co = (r.get("company") or "（未识别公司）").strip()
            pos = (r.get("position") or "").strip()
            return f"「{co} · {pos}」" if pos else f"「{co}」"

        if action == "invite":
            target = stage if stage in STAGE_INDEX else "interview1"
            label = (rec.get("signal_label") or "").strip() or f"{STAGE_LABELS[target]}邀约"
            if match:
                hi = STAGE_INDEX[match["highest_stage"]]
                if not stage or STAGE_INDEX.get(target, -1) <= hi:
                    reason_stage = STAGE_LABELS.get(target, "") if stage else ""
                    out["reason"] = (
                        f"该投递已到「{match['highest_stage_label']}」，不需要再记录"
                        f"「{reason_stage}邀约」" if reason_stage else
                        f"该投递已到「{match['highest_stage_label']}」，没有更晚的阶段可记邀约"
                    )
                    return out
                if match.get("invited_stage") == target and match.get("invited_label"):
                    out["reason"] = f"已记录过「{match['invited_label']}」，无需重复记录"
                    out["text"] = f"已记录「{match['invited_label']}」，无需重复"
                    return out
                out["stage"] = target
                out["label"] = label
                out["possible"] = True
                out["text"] = (
                    f"为{_who(match)}记录「{label}」，当前进度仍是「{match['stage_text']}」，"
                    f"等这一轮结果出来再推进通过"
                )
                return out
            # 匹配不到已有投递：先自动新建，再记录邀约
            out["stage"] = target
            out["label"] = label
            out["possible"] = True
            out["will_create"] = True
            out["text"] = f"未找到已有投递：将新建{_who(rec)}并记录「{label}」"
            return out

        if not match:
            if action == "advance":
                if stage not in STAGE_INDEX:
                    out["reason"] = "未识别出具体阶段，请手动选择要推进到的阶段"
                    return out
                out["possible"] = True
                out["will_create"] = True
                out["label"] = STAGE_LABELS[stage]
                out["text"] = f"未找到已有投递：将新建{_who(rec)}并推进到「{STAGE_LABELS[stage]}」"
                return out
            if action == "fail":
                out["possible"] = True
                out["will_create"] = True
                out["label"] = "未通过"
                out["text"] = f"未找到已有投递：将新建{_who(rec)}并标记为未通过"
                return out
            out["reason"] = "没找到对应的已有投递记录：可修改公司/岗位重新匹配，或改为新增投递处理"
            return out

        label = f"「{match['company']} · {match['position']}」" if match.get("position") else f"「{match['company']}」"
        if action == "advance":
            if stage not in STAGE_INDEX:
                out["reason"] = "未识别出具体阶段，请手动选择要推进到的阶段"
                return out
            if match["outcome"] in ("rejected", "withdrawn"):
                out["reason"] = (
                    f"匹配到的投递已是「{match['status_label']}」，可能不是同一次投递；"
                    f"如确认对应请直接编辑该记录，或改为新增投递"
                )
                return out
            hi = STAGE_INDEX[match["highest_stage"]]
            if STAGE_INDEX[stage] <= hi:
                out["reason"] = (
                    f"该投递已到「{match['highest_stage_label']}」，不需要再推进"
                    f"（如确需更正请直接编辑该记录）"
                )
                out["text"] = f"已是「{match['highest_stage_label']}」，无需变更"
                return out
            out["possible"] = True
            out["label"] = STAGE_LABELS[stage]
            out["text"] = (
                f"将{label}从「{match['stage_text']}」推进到「{STAGE_LABELS[stage]}」"
            )
            return out
        if action == "fail":
            if match["outcome"] == "rejected":
                out["reason"] = f"该投递已经是「{match['status_label']}」，不需要重复标记"
                out["text"] = f"已是「{match['status_label']}」，无需变更"
                return out
            if match["outcome"] == "offer":
                out["reason"] = "该投递已拿 Offer，不能标记未通过；如要更正请直接编辑该记录"
                return out
            if match["outcome"] == "withdrawn":
                out["reason"] = "该投递已标记为已放弃；如要改为未通过请直接编辑该记录"
                return out
            hi = STAGE_INDEX[match["highest_stage"]]
            next_key = STAGE_KEYS[hi + 1] if hi + 1 < len(STAGE_KEYS) else ""
            fail_label = FAIL_LABELS.get(next_key, STAGE_LABELS.get(next_key, "")) + "未通过"
            out["possible"] = True
            out["label"] = fail_label
            out["text"] = f"将{label}标记为「{fail_label}」（当前 {match['stage_text']}）"
            return out
        out["reason"] = f"未知动作：{action}"
        return out

    def get(self, app_id: str) -> dict[str, Any] | None:
        with self._connection() as conn:
            row = conn.execute("SELECT * FROM applications WHERE id = ?", (app_id,)).fetchone()
            if not row:
                return None
            events = self._events_for(conn, app_id)
        rec = self._decorate(dict(row), events, self._resume_info())
        if rec["needs_review"] and rec["kind"] == "update":
            rec["proposal"] = self._build_proposal(rec, self.list(include_drafts=False))
        return rec

    def list(self, status: str = "", q: str = "", include_drafts: bool = False) -> list[dict[str, Any]]:
        query = "SELECT * FROM applications"
        where = [] if include_drafts else ["needs_review = 0"]
        params: list[Any] = []
        if not include_drafts:
            query += " WHERE " + " AND ".join(where)
        query += " ORDER BY COALESCE(applied_at, '') DESC, created_at DESC"
        with self._connection() as conn:
            rows = conn.execute(query, params).fetchall()
            out: list[dict[str, Any]] = []
            for r in rows:
                ev = self._events_for(conn, r["id"])
                out.append((dict(r), ev))
        info = self._resume_info()
        records = [self._decorate(r, ev, info) for r, ev in out]
        status = (status or "").strip().lower()
        q_low = (q or "").strip().lower()
        filtered = []
        for rec in records:
            if status and status != "all":
                if status == "active" and rec["outcome"] != "":
                    continue
                if status == "offer" and rec["outcome"] != "offer":
                    continue
                if status == "rejected" and rec["outcome"] != "rejected":
                    continue
                if status == "withdrawn" and rec["outcome"] != "withdrawn":
                    continue
                if status == "draft" and not rec["needs_review"]:
                    continue
            if q_low and q_low not in (rec["company"] + " " + rec["position"] + " " + rec["note"] + " " + rec["channel"]).lower():
                continue
            filtered.append(rec)
        return filtered

    def drafts(self) -> list[dict[str, Any]]:
        records = self.list(include_drafts=True)
        apps = [r for r in records if not r["needs_review"]]
        out: list[dict[str, Any]] = []
        for r in records:
            if not r["needs_review"]:
                continue
            if r["kind"] == "update":
                r["proposal"] = self._build_proposal(r, apps)
            out.append(r)
        return out

    # ---------- 写操作 ----------
    def create(self, payload: dict[str, Any], *, source: str = "manual",
               needs_review: bool = False, ocr_text: str = "") -> dict[str, Any]:
        app_id = uuid.uuid4().hex[:12]
        now = _now()
        company = str(payload.get("company") or "").strip()
        applied_at = _norm_date(payload.get("applied_at"), _today())
        resume_id = str(payload.get("resume_id") or "").strip()
        version = payload.get("resume_version")
        try:
            version = int(version) if version not in (None, "") else None
        except (TypeError, ValueError):
            version = None
        version = self._resolve_default_version(resume_id, version)
        outcome = _norm_outcome(str(payload.get("outcome") or ""))
        # 草稿类型：new=新投递；update=已有投递的状态更新（附识别到的信号）
        kind = "update" if str(payload.get("kind") or "").strip() == "update" else "new"
        signal_action = str(payload.get("signal_action") or "").strip()
        signal_stage = str(payload.get("signal_stage") or "").strip()
        signal_label = str(payload.get("signal_label") or "").strip()
        if kind != "update":
            signal_action = signal_stage = signal_label = ""
        elif signal_action not in ("advance", "fail", "invite"):
            signal_action = ""
        if signal_stage not in STAGE_INDEX:
            signal_stage = ""
        if not needs_review and not company:
            raise ValueError("公司名称不能为空")
        with self._connection() as conn:
            conn.execute(
                "INSERT INTO applications (id, company, position, channel, applied_at, resume_id, "
                "resume_version, outcome, note, url, source, needs_review, ocr_text, kind, "
                "signal_action, signal_stage, signal_label, created_at, updated_at) "
                "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (
                    app_id, company, str(payload.get("position") or "").strip(),
                    str(payload.get("channel") or "").strip(), applied_at, resume_id, version,
                    outcome, str(payload.get("note") or "").strip(), str(payload.get("url") or "").strip(),
                    source, 1 if needs_review else 0, ocr_text, kind,
                    signal_action, signal_stage, signal_label, now, now,
                ),
            )
            conn.execute(
                "INSERT INTO application_events (id, application_id, stage, result, happened_at, note, created_at) "
                "VALUES (?,?,?,?,?,?,?)",
                (uuid.uuid4().hex[:12], app_id, "applied", "passed", applied_at, "", now),
            )
            if outcome == "offer":
                conn.execute(
                    "INSERT INTO application_events (id, application_id, stage, result, happened_at, note, created_at) "
                    "VALUES (?,?,?,?,?,?,?)",
                    (uuid.uuid4().hex[:12], app_id, "offer", "passed", applied_at, "", now),
                )
            elif outcome == "rejected":
                conn.execute(
                    "INSERT INTO application_events (id, application_id, stage, result, happened_at, note, created_at) "
                    "VALUES (?,?,?,?,?,?,?)",
                    (uuid.uuid4().hex[:12], app_id, "screening", "failed", applied_at, "", now),
                )
        result = self.get(app_id)
        assert result is not None
        return result

    def update(self, app_id: str, patch: dict[str, Any]) -> dict[str, Any] | None:
        allowed = ("company", "position", "channel", "applied_at", "resume_id", "resume_version",
                   "note", "url", "outcome", "needs_review",
                   "kind", "signal_action", "signal_stage", "signal_label")
        # 状态更新草稿的「确认」：不是把草稿变成普通投递，而是把建议动作应用到已匹配的已有投递上
        if "needs_review" in patch and not patch["needs_review"] and "kind" not in patch:
            cur = self.get(app_id)
            if cur and cur.get("needs_review") and cur.get("kind") == "update":
                edits = {k: v for k, v in patch.items() if k != "needs_review"}
                if edits:
                    self.update(app_id, edits)
                return self.confirm(app_id)
        with self._connection() as conn:
            row = conn.execute("SELECT * FROM applications WHERE id = ?", (app_id,)).fetchone()
            if not row:
                return None
            current = dict(row)
            now = _now()
            sets: dict[str, Any] = {}
            for key in allowed:
                if key not in patch:
                    continue
                value = patch[key]
                if key == "applied_at":
                    value = _norm_date(value, current["applied_at"] or _today())
                elif key == "outcome":
                    value = _norm_outcome(str(value))
                elif key == "resume_version":
                    if value in (None, ""):
                        value = None
                    else:
                        try:
                            value = int(value)
                        except (TypeError, ValueError):
                            continue
                elif key == "needs_review":
                    value = 1 if value else 0
                elif key == "kind":
                    value = "update" if str(value or "").strip() == "update" else "new"
                elif key == "signal_action":
                    value = str(value or "").strip()
                    if value not in ("advance", "fail", "invite", ""):
                        continue
                elif key == "signal_stage":
                    value = str(value or "").strip()
                    if value not in STAGE_INDEX:
                        value = ""
                elif key == "signal_label":
                    value = str(value or "").strip()
                elif key in ("company", "position", "channel", "note", "url", "resume_id"):
                    value = str(value or "").strip()
                sets[key] = value

            # 改绑简历：解绑时清空版本；改绑后未指定版本则取该简历当前版本
            if "resume_id" in sets:
                if not sets["resume_id"]:
                    sets["resume_version"] = None
                elif "resume_version" not in sets:
                    sets["resume_version"] = self._resolve_default_version(sets["resume_id"], None)

            new_outcome = sets.get("outcome", current["outcome"] or "")
            # 重置为「进行中」：清掉 failed 事件并回到正常状态
            if "outcome" in patch and new_outcome == "":
                conn.execute("DELETE FROM application_events WHERE application_id = ? AND result = 'failed'", (app_id,))
            # 改为 Offer：确保有 offer passed 事件
            if "outcome" in patch and new_outcome == "offer":
                has_offer = conn.execute(
                    "SELECT 1 FROM application_events WHERE application_id = ? AND stage = 'offer' AND result = 'passed'",
                    (app_id,),
                ).fetchone()
                if not has_offer:
                    conn.execute(
                        "INSERT INTO application_events (id, application_id, stage, result, happened_at, note, created_at) "
                        "VALUES (?,?,?,?,?,?,?)",
                        (uuid.uuid4().hex[:12], app_id, "offer", "passed", _today(), "", now),
                    )

            if sets:
                sets["updated_at"] = now
                cols = ", ".join(f"{k} = ?" for k in sets)
                conn.execute(f"UPDATE applications SET {cols} WHERE id = ?", list(sets.values()) + [app_id])
            # 投递日期同步到 applied 事件
            if "applied_at" in sets:
                conn.execute(
                    "UPDATE application_events SET happened_at = ? WHERE application_id = ? AND stage = 'applied'",
                    (sets["applied_at"], app_id),
                )
        return self.get(app_id)

    def advance(self, app_id: str, stage: str | None = None, happened_at: str = "",
                note: str = "") -> dict[str, Any]:
        rec = self.get(app_id)
        if not rec:
            raise ValueError("投递记录不存在")
        hi = STAGE_INDEX[rec["highest_stage"]]
        if stage:
            if stage not in STAGE_INDEX:
                raise ValueError(f"未知阶段：{stage}")
            target_idx = STAGE_INDEX[stage]
            if target_idx <= hi:
                raise ValueError("目标阶段必须晚于当前已到达阶段")
        else:
            if hi + 1 >= len(STAGE_KEYS):
                raise ValueError("已经是 Offer 阶段，没有下一阶段了")
            target_idx = hi + 1
        target = STAGE_KEYS[target_idx]
        when = _norm_date(happened_at, _today())
        now = _now()
        with self._connection() as conn:
            conn.execute(
                "INSERT INTO application_events (id, application_id, stage, result, happened_at, note, created_at) "
                "VALUES (?,?,?,?,?,?,?)",
                (uuid.uuid4().hex[:12], app_id, target, "passed", when, note.strip(), now),
            )
            if target == "offer":
                conn.execute("UPDATE applications SET outcome = 'offer', updated_at = ? WHERE id = ?", (now, app_id))
            else:
                conn.execute(
                    "UPDATE applications SET outcome = '', updated_at = ? WHERE id = ?", (now, app_id)
                )
                conn.execute(
                    "DELETE FROM application_events WHERE application_id = ? AND result = 'failed'", (app_id,)
                )
        result = self.get(app_id)
        assert result is not None
        return result

    def mark_failed(self, app_id: str, happened_at: str = "", note: str = "") -> dict[str, Any]:
        rec = self.get(app_id)
        if not rec:
            raise ValueError("投递记录不存在")
        hi = STAGE_INDEX[rec["highest_stage"]]
        if hi >= OFFER_IDX:
            raise ValueError("已拿到 Offer，不需要标记未通过")
        target = STAGE_KEYS[hi + 1]
        when = _norm_date(happened_at, _today())
        now = _now()
        with self._connection() as conn:
            conn.execute(
                "INSERT INTO application_events (id, application_id, stage, result, happened_at, note, created_at) "
                "VALUES (?,?,?,?,?,?,?)",
                (uuid.uuid4().hex[:12], app_id, target, "failed", when, note.strip(), now),
            )
            conn.execute("UPDATE applications SET outcome = 'rejected', updated_at = ? WHERE id = ?", (now, app_id))
        result = self.get(app_id)
        assert result is not None
        return result

    def add_invite(self, app_id: str, stage: str, happened_at: str = "",
                   note: str = "") -> dict[str, Any]:
        """记录一条「邀约」（面试/笔试约在何时），不改变已通过阶段；同一阶段重复记录会更新原邀约。"""
        rec = self.get(app_id)
        if not rec:
            raise ValueError("投递记录不存在")
        if not stage or stage not in STAGE_INDEX or stage == "applied":
            raise ValueError(f"未知的邀约阶段：{stage}")
        if rec.get("outcome") in ("rejected", "withdrawn"):
            raise ValueError("该投递已结束（未通过/已放弃），无法记录邀约")
        hi = STAGE_INDEX[rec["highest_stage"]]
        if STAGE_INDEX[stage] <= hi:
            raise ValueError("邀约阶段必须晚于当前已通过阶段")
        when = _norm_date(happened_at, _today())
        now = _now()
        label = (note or "").strip() or f"{STAGE_LABELS[stage]}邀约"
        existing = [e for e in rec.get("events", [])
                    if e.get("result") == "invited" and e.get("stage") == stage]
        with self._connection() as conn:
            if existing:
                conn.execute(
                    "UPDATE application_events SET happened_at = ?, note = ? WHERE id = ?",
                    (when, label, existing[-1]["id"]),
                )
            else:
                conn.execute(
                    "INSERT INTO application_events (id, application_id, stage, result, happened_at, note, created_at) "
                    "VALUES (?,?,?,?,?,?,?)",
                    (uuid.uuid4().hex[:12], app_id, stage, "invited", when, label, now),
                )
            conn.execute("UPDATE applications SET updated_at = ? WHERE id = ?", (now, app_id))
        result = self.get(app_id)
        assert result is not None
        return result

    def confirm(self, app_id: str) -> dict[str, Any] | None:
        """确认草稿：新投递草稿 → 转正入库；状态更新草稿 → 应用建议动作（无匹配记录时自动新建再应用）并删除草稿。"""
        rec = self.get(app_id)
        if not rec:
            return None
        if rec.get("kind") != "update":
            return self.update(app_id, {"needs_review": False})
        prop = rec.get("proposal") or {}
        action = prop.get("action") or ""
        match = prop.get("matched")
        # 状态变化发生的日期：识别到的日期若在未来（例如只 OCR 到了面试日期），回退到今天
        when = rec.get("applied_at") or _today()
        if when > _today():
            when = _today()
        label = (prop.get("label") or rec.get("signal_label") or "状态更新").strip()
        target_stage = prop.get("stage") or rec.get("signal_stage") or ""
        if not match:
            if not (prop.get("will_create") and prop.get("possible")):
                raise ValueError("没匹配到已有投递记录：请修改公司/岗位重新匹配，或改为新增投递")
            # 没有历史记录：先新建一条投递，再把识别到的进度/约面/未通过挂上去
            created = self.create(
                {
                    "company": rec.get("company", ""),
                    "position": rec.get("position", ""),
                    "channel": rec.get("channel", ""),
                    "applied_at": when,
                    "note": "",
                },
                source=rec.get("source") or "screen_ocr",
            )
            new_id = created["id"]
            try:
                if action == "invite":
                    result = self.add_invite(new_id, target_stage or "interview1", when, label)
                elif action == "advance":
                    result = self.advance(new_id, target_stage or None, when, f"截屏识别：{label}")
                else:
                    result = self.mark_failed(new_id, when, f"截屏识别：{label}")
            except ValueError:
                # 应用失败时至少保留新建的投递，不丢记录
                self.delete(app_id)
                return self.get(new_id)
            self.delete(app_id)
            return result
        target_id = match["id"]
        if not prop.get("possible"):
            # 已经处于目标状态（无需变更）：不重复记事件，只丢弃草稿
            self.delete(app_id)
            return self.get(target_id)
        if action not in ("advance", "fail", "invite"):
            raise ValueError("请选择更新动作（记录邀约、推进阶段或标记未通过）")
        try:
            if action == "invite":
                result = self.add_invite(target_id, target_stage, when, label)
            elif action == "advance":
                result = self.advance(target_id, target_stage or None, when, f"截屏识别：{label}")
            else:
                result = self.mark_failed(target_id, when, f"截屏识别：{label}")
        except ValueError:
            # 状态已变化等原因无法应用：删掉草稿，返回该记录当前状态
            self.delete(app_id)
            return self.get(target_id)
        self.delete(app_id)
        return result

    def delete(self, app_id: str) -> bool:
        with self._connection() as conn:
            cur = conn.execute("DELETE FROM applications WHERE id = ?", (app_id,))
            conn.execute("DELETE FROM application_events WHERE application_id = ?", (app_id,))
        return cur.rowcount > 0

    def find_similar(self, company: str, position: str = "") -> dict[str, Any] | None:
        """草稿查重：同公司且（岗位相同或任一为空）且未结束的投递。"""
        company = (company or "").strip()
        if not company:
            return None
        position = (position or "").strip().lower()
        for rec in self.list(include_drafts=False):
            if rec["outcome"] in ("rejected", "withdrawn"):
                continue
            if rec["company"].strip() != company:
                continue
            other = (rec["position"] or "").strip().lower()
            if not position or not other or position in other or other in position:
                return rec
        return None

    # ---------- CSV 导入导出 ----------
    CSV_HEADERS = ["公司", "岗位", "渠道", "投递日期", "简历", "简历版本", "结果状态", "阶段记录", "备注", "链接"]

    def export_csv(self, include_drafts: bool = False) -> str:
        buf = io.StringIO()
        writer = csv.writer(buf)
        writer.writerow(self.CSV_HEADERS)
        for rec in self.list(include_drafts=include_drafts):
            if rec["needs_review"] and not include_drafts:
                continue
            resume_title = rec.get("resume_title") or ""
            writer.writerow([
                rec["company"], rec["position"], rec["channel"], rec["applied_at"],
                resume_title, rec.get("resume_version") or "",
                OUTCOME_LABELS.get(rec["outcome"], rec["outcome"]),
                _fmt_events_for_csv(rec["events"]),
                rec["note"], rec["url"],
            ])
        return "\ufeff" + buf.getvalue()

    def import_csv(self, csv_text: str, *, source: str = "csv_import") -> dict[str, Any]:
        text = (csv_text or "").lstrip("\ufeff")
        reader = csv.DictReader(io.StringIO(text))
        info = self._resume_info()
        title_to_id: dict[str, str] = {}
        for rid, meta in info.items():
            title_to_id.setdefault(meta["title"].strip(), rid)

        imported = 0
        skipped = 0
        errors: list[str] = []
        existing = {(r["company"], r["position"], r["applied_at"]) for r in self.list(include_drafts=False)}

        def pick(row: dict[str, str], *keys: str) -> str:
            for k in keys:
                if k in row and row[k] not in (None, ""):
                    return str(row[k]).strip()
            return ""

        for line_no, raw in enumerate(reader, start=2):
            row = {(k or "").strip(): (v if isinstance(v, str) else "") for k, v in raw.items()}
            company = pick(row, "公司", "company")
            position = pick(row, "岗位", "position")
            applied_at = _norm_date(pick(row, "投递日期", "applied_at"), "")
            if not company:
                if any(v.strip() for v in row.values()):
                    errors.append(f"第 {line_no} 行缺少公司名，已跳过")
                continue
            if applied_at and (company, position, applied_at) in existing:
                skipped += 1
                continue
            resume_title = pick(row, "简历", "resume_title", "resume")
            version_raw = pick(row, "简历版本", "resume_version")
            try:
                version = int(version_raw) if version_raw else None
            except ValueError:
                version = None
            resume_id = title_to_id.get(resume_title, "")
            if resume_title and not resume_id:
                errors.append(f"第 {line_no} 行简历「{resume_title}」不在简历库中，按未绑定处理")
            outcome_label = pick(row, "结果状态", "outcome")
            outcome = _norm_outcome(outcome_label)
            events_raw = pick(row, "阶段记录", "events")
            note = pick(row, "备注", "note")
            url = pick(row, "链接", "url")

            # 优先还原导出的阶段事件；否则按文字阶段/结果重建
            events: list[tuple[str, str, str]] = []
            if events_raw:
                for part in events_raw.split(";"):
                    part = part.strip()
                    if not part or "=" not in part:
                        continue
                    stage_part, rest = part.split("=", 1)
                    stage = stage_part.strip()
                    if stage not in STAGE_INDEX:
                        continue
                    if "@" in rest:
                        result_part, when = rest.split("@", 1)
                    else:
                        result_part, when = rest, ""
                    result = "failed" if result_part.strip() == "failed" else "passed"
                    events.append((stage, result, _norm_date(when, "")))

            try:
                if not applied_at:
                    applied_dates = [w for _, _, w in events if w]
                    applied_at = min(applied_dates) if applied_dates else _today()
                app_id = uuid.uuid4().hex[:12]
                now = _now()
                version = self._resolve_default_version(resume_id, version) if resume_id else None
                with self._connection() as conn:
                    conn.execute(
                        "INSERT INTO applications (id, company, position, channel, applied_at, resume_id, "
                        "resume_version, outcome, note, url, source, needs_review, ocr_text, created_at, updated_at) "
                        "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                        (
                            app_id, company, position, pick(row, "渠道", "channel"), applied_at,
                            resume_id, version, "", note, url, source, 0, "", now, now,
                        ),
                    )
                    if events:
                        has_applied = any(s == "applied" and r == "passed" for s, r, _ in events)
                        if not has_applied:
                            conn.execute(
                                "INSERT INTO application_events (id, application_id, stage, result, happened_at, note, created_at) "
                                "VALUES (?,?,?,?,?,?,?)",
                                (uuid.uuid4().hex[:12], app_id, "applied", "passed", applied_at, "", now),
                            )
                        for stage, result, when in events:
                            conn.execute(
                                "INSERT INTO application_events (id, application_id, stage, result, happened_at, note, created_at) "
                                "VALUES (?,?,?,?,?,?,?)",
                                (uuid.uuid4().hex[:12], app_id, stage, result, when or applied_at, "", now),
                            )
                        has_failed = any(r == "failed" for _, r, _ in events)
                        has_offer = any(s == "offer" and r == "passed" for s, r, _ in events)
                        final_outcome = ""
                        if outcome:
                            final_outcome = outcome
                        elif has_offer:
                            final_outcome = "offer"
                        elif has_failed:
                            final_outcome = "rejected"
                        conn.execute("UPDATE applications SET outcome = ? WHERE id = ?", (final_outcome, app_id))
                    elif outcome == "offer":
                        conn.execute(
                            "INSERT INTO application_events (id, application_id, stage, result, happened_at, note, created_at) "
                            "VALUES (?,?,?,?,?,?,?)",
                            (uuid.uuid4().hex[:12], app_id, "applied", "passed", applied_at, "", now),
                        )
                        conn.execute(
                            "INSERT INTO application_events (id, application_id, stage, result, happened_at, note, created_at) "
                            "VALUES (?,?,?,?,?,?,?)",
                            (uuid.uuid4().hex[:12], app_id, "offer", "passed", applied_at, "", now),
                        )
                        conn.execute("UPDATE applications SET outcome = 'offer' WHERE id = ?", (app_id,))
                    else:
                        conn.execute(
                            "INSERT INTO application_events (id, application_id, stage, result, happened_at, note, created_at) "
                            "VALUES (?,?,?,?,?,?,?)",
                            (uuid.uuid4().hex[:12], app_id, "applied", "passed", applied_at, "", now),
                        )
                        if outcome == "rejected":
                            conn.execute(
                                "INSERT INTO application_events (id, application_id, stage, result, happened_at, note, created_at) "
                                "VALUES (?,?,?,?,?,?,?)",
                                (uuid.uuid4().hex[:12], app_id, "screening", "failed", applied_at, "", now),
                            )
                            conn.execute("UPDATE applications SET outcome = 'rejected' WHERE id = ?", (app_id,))
                        elif outcome == "withdrawn":
                            conn.execute("UPDATE applications SET outcome = 'withdrawn' WHERE id = ?", (app_id,))
                existing.add((company, position, applied_at))
                imported += 1
            except Exception as exc:  # noqa: BLE001
                errors.append(f"第 {line_no} 行导入失败：{exc}")
        return {"imported": imported, "skipped": skipped, "errors": errors}

    # ---------- 统计与建议 ----------
    def stats(self) -> dict[str, Any]:
        all_records = self.list(include_drafts=True)
        drafts = [r for r in all_records if r["needs_review"]]
        apps = [r for r in all_records if not r["needs_review"]]
        total = len(apps)
        info = self._resume_info()

        # 漏斗
        funnel = []
        prev = total
        for idx, (key, label) in enumerate(STAGES):
            reached = sum(1 for r in apps if _reach_idx(r) >= idx)
            funnel.append({
                "stage": key,
                "label": label,
                "reached": reached,
                "from_prev": _rate(reached, prev) if idx > 0 else (1.0 if total else 0.0),
                "from_start": _rate(reached, total),
            })
            prev = reached

        # 最大流失环节
        bottleneck: dict[str, Any] = {"found": False}
        best_drop = 0
        best_rate = 0.0
        for i in range(1, len(funnel)):
            before = funnel[i - 1]["reached"]
            after = funnel[i]["reached"]
            if before <= 0:
                continue
            dropped = before - after
            rate = dropped / before
            if dropped > best_drop or (dropped == best_drop and rate > best_rate):
                best_drop, best_rate = dropped, rate
                bottleneck = {
                    "found": True,
                    "from_stage": funnel[i - 1]["stage"],
                    "from_label": funnel[i - 1]["label"],
                    "to_stage": funnel[i]["stage"],
                    "to_label": funnel[i]["label"],
                    "reached_before": before,
                    "reached_after": after,
                    "dropped": dropped,
                    "drop_rate": round(rate, 3),
                }

        totals = {
            "applications": total,
            "active": sum(1 for r in apps if r["outcome"] == ""),
            "offer": sum(1 for r in apps if r["outcome"] == "offer"),
            "rejected": sum(1 for r in apps if r["outcome"] == "rejected"),
            "withdrawn": sum(1 for r in apps if r["outcome"] == "withdrawn"),
            "drafts": len(drafts),
            "screening_passed": funnel[1]["reached"],
            "interview_reached": funnel[STAGE_INDEX["interview1"]]["reached"],
            "stale": sum(1 for r in apps if r["stale"]),
        }

        # 按简历版本
        groups: dict[tuple[str, int], dict[str, Any]] = {}
        for r in apps:
            rid = r.get("resume_id") or ""
            ver = int(r.get("resume_version") or 0)
            key = (rid, ver)
            if key not in groups:
                meta = info.get(rid, {})
                if rid:
                    title = meta.get("title") or f"简历 {rid[:6]}"
                    vmeta = meta.get("versions", {}).get(ver, {})
                    label = f"{title} v{ver}" if ver else f"{title}（未指定版本）"
                    groups[key] = {
                        "resume_id": rid,
                        "resume_title": title,
                        "resume_target_role": meta.get("target_role", ""),
                        "version": ver or None,
                        "label": label,
                        "version_note": vmeta.get("note", ""),
                        "is_current": bool(ver and ver == meta.get("current_version")),
                        "applications": 0, "screening_passed": 0, "interview_reached": 0,
                        "offer": 0, "rejected": 0, "active": 0, "withdrawn": 0,
                        "latest_applied_at": "",
                    }
                else:
                    groups[key] = {
                        "resume_id": "", "resume_title": "", "resume_target_role": "",
                        "version": None, "label": "未绑定简历版本", "version_note": "",
                        "is_current": False,
                        "applications": 0, "screening_passed": 0, "interview_reached": 0,
                        "offer": 0, "rejected": 0, "active": 0, "withdrawn": 0,
                        "latest_applied_at": "",
                    }
            g = groups[key]
            hi = _reach_idx(r)
            g["applications"] += 1
            if hi >= STAGE_INDEX["screening"]:
                g["screening_passed"] += 1
            if hi >= STAGE_INDEX["interview1"]:
                g["interview_reached"] += 1
            if r["outcome"] == "offer":
                g["offer"] += 1
            elif r["outcome"] == "rejected":
                g["rejected"] += 1
            elif r["outcome"] == "withdrawn":
                g["withdrawn"] += 1
            else:
                g["active"] += 1
            g["latest_applied_at"] = max(g["latest_applied_at"], r.get("applied_at") or "")
        by_version = list(groups.values())
        for g in by_version:
            g["screening_rate"] = _rate(g["screening_passed"], g["applications"])
            g["interview_rate"] = _rate(g["interview_reached"], g["applications"])
        by_version.sort(key=lambda g: (0 if g["resume_id"] else 1, -g["applications"], g["label"]))

        # 按渠道
        ch_groups: dict[str, dict[str, Any]] = {}
        for r in apps:
            name = (r.get("channel") or "").strip() or "未填"
            g = ch_groups.setdefault(name, {
                "channel": name, "applications": 0, "screening_passed": 0,
                "interview_reached": 0, "offer": 0,
            })
            hi = _reach_idx(r)
            g["applications"] += 1
            if hi >= STAGE_INDEX["screening"]:
                g["screening_passed"] += 1
            if hi >= STAGE_INDEX["interview1"]:
                g["interview_reached"] += 1
            if r["outcome"] == "offer":
                g["offer"] += 1
        by_channel = list(ch_groups.values())
        for g in by_channel:
            g["screening_rate"] = _rate(g["screening_passed"], g["applications"])
        by_channel.sort(key=lambda g: (-g["applications"], g["channel"]))

        # 按月
        month_groups: dict[str, dict[str, Any]] = {}
        for r in apps:
            month = (r.get("applied_at") or "")[:7] or "未知"
            g = month_groups.setdefault(month, {
                "month": month, "applications": 0, "screening_passed": 0, "interview_reached": 0, "offer": 0,
            })
            hi = _reach_idx(r)
            g["applications"] += 1
            if hi >= STAGE_INDEX["screening"]:
                g["screening_passed"] += 1
            if hi >= STAGE_INDEX["interview1"]:
                g["interview_reached"] += 1
            if r["outcome"] == "offer":
                g["offer"] += 1
        by_month = [month_groups[k] for k in sorted(month_groups)]

        # 按公司（投递最多的前 12 家）
        co_groups: dict[str, dict[str, Any]] = {}
        for r in apps:
            name = (r.get("company") or "").strip() or "未填"
            g = co_groups.setdefault(name, {
                "company": name, "applications": 0, "screening_passed": 0,
                "interview_reached": 0, "offer": 0,
            })
            hi = _reach_idx(r)
            g["applications"] += 1
            if hi >= STAGE_INDEX["screening"]:
                g["screening_passed"] += 1
            if hi >= STAGE_INDEX["interview1"]:
                g["interview_reached"] += 1
            if r["outcome"] == "offer":
                g["offer"] += 1
        by_company = sorted(co_groups.values(), key=lambda g: (-g["applications"], g["company"]))[:12]

        unpinned = sum(1 for r in apps if not r.get("resume_id"))
        stale_list = [r for r in apps if r["stale"]]
        suggestions = build_suggestions(
            totals, funnel, by_version, by_channel, bottleneck, stale_list, unpinned
        )

        return {
            "totals": totals,
            "funnel": funnel,
            "bottleneck": bottleneck,
            "by_version": by_version,
            "by_channel": by_channel,
            "by_month": by_month,
            "by_company": by_company,
            "suggestions": suggestions,
            "stages": [{"key": k, "label": v} for k, v in STAGES],
            "channels": CHANNELS,
        }


# ---------------------------------------------------------------------------
# 规则化调整建议（可解释：每条都给出数字依据与可执行动作）
# ---------------------------------------------------------------------------

def build_suggestions(
    totals: dict[str, Any],
    funnel: list[dict[str, Any]],
    by_version: list[dict[str, Any]],
    by_channel: list[dict[str, Any]],
    bottleneck: dict[str, Any],
    stale_list: list[dict[str, Any]],
    unpinned: int,
) -> list[dict[str, Any]]:
    sugs: list[dict[str, Any]] = []
    total = totals["applications"]
    if total == 0:
        return [{
            "level": "info", "kind": "empty",
            "title": "还没有投递记录",
            "detail": "记录第一笔投递后，这里会自动生成漏斗、各版本简历通过率与调整建议。",
            "actions": [
                "点「记一笔投递」手动添加，或在招聘页面按 Ctrl+Alt+J 截屏识别自动生成草稿",
            ],
        }]

    if total < 5:
        sugs.append({
            "level": "info", "kind": "small_sample",
            "title": f"样本还少（目前 {total} 份投递）",
            "detail": "投递少于 5 份时，通过率波动很大，下面的版本/渠道结论只能当参考；积累到 5–8 份后再做取舍更稳。",
            "actions": ["先保持当前策略继续投递，并保证每笔都绑定所用简历版本"],
        })

    vgroups = [g for g in by_version if g["resume_id"]]
    comparable = [g for g in vgroups if g["applications"] >= 2]
    if len(comparable) >= 2:
        best = max(comparable, key=lambda g: (g["screening_rate"], g["applications"]))
        for g in comparable:
            if g["resume_id"] == best["resume_id"] and g["version"] == best["version"]:
                continue
            if g["applications"] < 3:
                continue
            gap = best["screening_rate"] - g["screening_rate"]
            if gap >= 0.25 and (g["applications"] - g["screening_passed"]) >= 2:
                level = "high" if (gap >= 0.4 or g["screening_passed"] == 0) else "mid"
                sugs.append({
                    "level": level, "kind": "version_gap",
                    "title": f"「{g['label']}」初筛通过率明显低于「{best['label']}」",
                    "detail": (
                        f"「{g['label']}」投 {g['applications']} 份，初筛通过 {g['screening_passed']} 份"
                        f"（{_pct(g['screening_rate'])}）；「{best['label']}」投 {best['applications']} 份，"
                        f"通过 {best['screening_passed']} 份（{_pct(best['screening_rate'])}），相差 "
                        f"{round(gap * 100)} 个百分点。"
                    ),
                    "actions": [
                        f"在「简历版本」里对比「{g['label']}」与「{best['label']}」的 diff，找出多改/少改的内容",
                        f"先用「{best['label']}」的写法为基线，单变量改动后再小批量投递验证",
                        f"把「{g['label']}」丢进「简历诊断」，优先修高危项",
                    ],
                })
    elif vgroups and total >= 5:
        sugs.append({
            "level": "info", "kind": "version_sample",
            "title": "各简历版本样本不足，暂时无法比较效果",
            "detail": "目前每个版本都只投了不到 2 份，版本之间没有可比性；同一版本至少投 3 份再评估更有意义。",
            "actions": ["选定一个版本连续投 3–5 份后再决定要不要改", "投递时务必在下拉里绑定实际使用的简历版本"],
        })

    if vgroups:
        bound_apps = sum(g["applications"] for g in vgroups)
        bound_passed = sum(g["screening_passed"] for g in vgroups)
        if bound_apps >= 3 and bound_passed == 0:
            sugs.append({
                "level": "high", "kind": "no_screening_pass",
                "title": "目前没有一版简历通过过初筛",
                "detail": f"已绑定版本的 {bound_apps} 份投递里，初筛通过 0 份；问题更可能在简历本身或投递岗位匹配度，而不是个别版本差异。",
                "actions": STAGE_ADVICE["screening"] + ["检查是否用了统一模板海投：训练营/课程类项目描述要具体到指标和取舍"],
            })

    ch = [c for c in by_channel if c["channel"] != "未填"]
    if len(ch) >= 2:
        best_c = max(ch, key=lambda c: (c["screening_rate"], c["applications"]))
        if best_c["applications"] >= 2:
            for c in ch:
                if c["channel"] == best_c["channel"] or c["applications"] < 3:
                    continue
                gap = best_c["screening_rate"] - c["screening_rate"]
                if gap >= 0.3 and (c["applications"] - c["screening_passed"]) >= 2:
                    sugs.append({
                        "level": "mid", "kind": "channel_gap",
                        "title": f"渠道「{c['channel']}」初筛通过率偏低",
                        "detail": (
                            f"「{c['channel']}」投 {c['applications']} 份，初筛通过 {c['screening_passed']} 份"
                            f"（{_pct(c['screening_rate'])}）；「{best_c['channel']}」投 {best_c['applications']} 份，"
                            f"通过 {best_c['screening_passed']} 份（{_pct(best_c['screening_rate'])}）。"
                        ),
                        "actions": [
                            f"把更多投递预算放到「{best_c['channel']}」，减少「{c['channel']}」的盲投",
                            "不同渠道的简历筛选方式不同：内推/官网更看岗位匹配，平台更容易被海投淹没",
                        ],
                    })

    if (bottleneck.get("found") and bottleneck["reached_before"] >= 4
            and bottleneck["drop_rate"] >= 0.5 and total >= 5):
        to_stage = bottleneck["to_stage"]
        level = "high" if bottleneck["drop_rate"] >= 0.7 else "mid"
        if to_stage == "offer":
            title = "多项流程停在 Offer 前一步"
        else:
            title = f"最大流失在「{bottleneck['to_label']}」环节"
        sugs.append({
            "level": level, "kind": "bottleneck",
            "title": title,
            "detail": (
                f"从「{bottleneck['from_label']}」到「{bottleneck['to_label']}」："
                f"{bottleneck['reached_before']} 份里只有 {bottleneck['reached_after']} 份通过，"
                f"流失 {bottleneck['dropped']} 份（{_pct(bottleneck['drop_rate'])}）。"
            ),
            "actions": STAGE_ADVICE.get(to_stage, []),
        })

    if stale_list:
        n = len(stale_list)
        names = "、".join(f"{s['company'] or '未填公司'}（{s['days_since_last']} 天）" for s in stale_list[:3])
        more = " 等" if n > 3 else ""
        sugs.append({
            "level": "mid" if n >= 2 else "info", "kind": "stale",
            "title": f"{n} 份投递已停滞超过 14 天",
            "detail": f"超过两周没有任何进展：{names}{more}。",
            "actions": [
                "去官网/公众号/HR 处确认进度，仍未回复基本可按默拒处理",
                "把它们标成「未通过」或「已放弃」，避免进行中的数字虚高",
            ],
        })

    if unpinned > 0:
        sugs.append({
            "level": "info", "kind": "unpinned",
            "title": f"{unpinned} 份投递没有绑定简历版本",
            "detail": "未绑定版本的投递会计入总数，但不会进入版本对比，版本通过率会偏低或失真。",
            "actions": ["编辑这些记录，选择投递时实际使用的简历和版本号"],
        })

    order = {"high": 0, "mid": 1, "info": 2}
    sugs.sort(key=lambda s: order.get(s["level"], 3))
    return sugs[:6]
