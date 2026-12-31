"""职位推荐：可配置信息源、URL/本地文件拉取、已投递去重、公司屏蔽与半自动投递辅助。

设计要点：
- 信息源只做「静态内容拉取 + 结构化解析」（JSON / CSV / XLSX / Markdown 表格 / HTML 表格），
  动态渲染页面需先导出为静态文件或公开接口，不绕过登录态与站点权限；
  XLSX 解析使用标准库 zipfile + ElementTree，并提取单元格超链接。
- 去重优先按链接指纹，其次按「公司归一化 + 岗位归一化」；同时交叉比对已投递记录，
  登记投递后自动反喂去重。
- 屏蔽按公司维度持久化，点「不感兴趣」后可随时恢复。
- 半自动投递助手只负责打开招聘页、备好简历版本与内推码/常用字段、投后一键登记，
  不代替用户填写或提交公司表单。
"""

from __future__ import annotations

import csv
import hashlib
import io
import json
import posixpath
import re
import sqlite3
import urllib.request
import uuid
import xml.etree.ElementTree as ET
import zipfile
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_JOBS_DB = ROOT / "data" / "jobs.db"

FIELD_ALIASES: dict[str, tuple[str, ...]] = {
    "company": ("公司", "公司名称", "企业", "企业名称", "company", "company_name", "employer", "org"),
    "position": ("岗位", "职位", "岗位名称", "职位名称", "招聘方向", "position", "job", "title", "role", "job_title"),
    "url": ("链接", "投递链接", "招聘链接", "内推链接", "网址", "url", "link", "apply_url", "job_url", "href"),
    "location": ("地点", "工作地点", "城市", "base", "location", "city"),
    "industry": ("行业", "行业类型", "industry", "sector"),
    "job_type": ("招聘类型", "类型", "实习/校招", "job_type", "type", "category"),
    "referral_code": ("内推码", "内推码/链接", "内推码(区分大小写)", "referral_code", "referral", "code", "内推"),
    "note": ("备注", "说明", "note", "remark", "description"),
    "source_updated_at": ("更新时间", "更新日期", "更新于", "updated_at", "update_time", "updated"),
}

SCHEMA = """
CREATE TABLE IF NOT EXISTS job_sources (
    id TEXT PRIMARY KEY,
    name TEXT NOT NULL DEFAULT '',
    url TEXT NOT NULL DEFAULT '',
    kind TEXT NOT NULL DEFAULT 'auto',
    enabled INTEGER NOT NULL DEFAULT 1,
    field_map TEXT NOT NULL DEFAULT '{}',
    last_fetched_at TEXT,
    last_status TEXT NOT NULL DEFAULT '',
    last_error TEXT NOT NULL DEFAULT '',
    created_at TEXT,
    updated_at TEXT
);
CREATE TABLE IF NOT EXISTS job_items (
    id TEXT PRIMARY KEY,
    source_id TEXT NOT NULL DEFAULT '',
    source_name TEXT NOT NULL DEFAULT '',
    fingerprint TEXT NOT NULL UNIQUE,
    company TEXT NOT NULL DEFAULT '',
    company_norm TEXT NOT NULL DEFAULT '',
    position TEXT NOT NULL DEFAULT '',
    position_norm TEXT NOT NULL DEFAULT '',
    url TEXT NOT NULL DEFAULT '',
    url_norm TEXT NOT NULL DEFAULT '',
    location TEXT NOT NULL DEFAULT '',
    industry TEXT NOT NULL DEFAULT '',
    job_type TEXT NOT NULL DEFAULT '',
    referral_code TEXT NOT NULL DEFAULT '',
    note TEXT NOT NULL DEFAULT '',
    source_updated_at TEXT NOT NULL DEFAULT '',
    discovered_at TEXT,
    registered_at TEXT,
    application_id TEXT,
    skip_reason TEXT NOT NULL DEFAULT ''
);
CREATE INDEX IF NOT EXISTS idx_jobs_discovered ON job_items(discovered_at DESC);
CREATE INDEX IF NOT EXISTS idx_jobs_company ON job_items(company_norm);
CREATE TABLE IF NOT EXISTS blocked_companies (
    company_norm TEXT PRIMARY KEY,
    company TEXT NOT NULL DEFAULT '',
    reason TEXT NOT NULL DEFAULT '',
    created_at TEXT
);
"""


def _now() -> str:
    return datetime.now().isoformat(timespec="seconds")


def _s(v: Any) -> str:
    return str(v or "").strip()


def norm_company(name: str) -> str:
    s = re.sub(r"[（(【\[].*?[）)】\]]", "", _s(name))
    s = re.sub(r"\s+", "", s).lower()
    s = re.sub(r"(股份有限公司|有限责任公司|有限公司|集团|控股|\(中国\)|（中国）)$", "", s)
    return s


def norm_position(name: str) -> str:
    s = re.sub(r"[（(【\[].*?[）)】\]]", "", _s(name))
    return re.sub(r"\s+", "", s).lower()


def norm_url(url: str) -> str:
    s = _s(url).lower().rstrip("/")
    s = re.sub(r"^https?://(www\.)?", "", s)
    return s


def fingerprint(company: str, position: str, url: str) -> str:
    c, p, u = norm_company(company), norm_position(position), norm_url(url)
    core = u or f"{c}|{p}"
    return hashlib.sha256(core.encode("utf-8")).hexdigest()[:24]


class JobStore:
    def __init__(self, db_path: Path = DEFAULT_JOBS_DB, applications: Any = None,
                 resumes: Any = None) -> None:
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self.applications = applications
        self.resumes = resumes
        with self._connection() as conn:
            conn.executescript(SCHEMA)
            cols = {r[1] for r in conn.execute("PRAGMA table_info(job_items)").fetchall()}
            if "skip_reason" not in cols:
                conn.execute("ALTER TABLE job_items ADD COLUMN skip_reason TEXT NOT NULL DEFAULT ''")
            if "source_updated_at" not in cols:
                conn.execute("ALTER TABLE job_items ADD COLUMN source_updated_at TEXT NOT NULL DEFAULT ''")
            conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_jobs_updated ON job_items(source_updated_at DESC)"
            )

    @contextmanager
    def _connection(self):
        conn = sqlite3.connect(str(self.db_path), timeout=10)
        conn.row_factory = sqlite3.Row
        try:
            yield conn
            conn.commit()
        finally:
            conn.close()

    # ---------- 信息源 ----------
    def list_sources(self) -> list[dict[str, Any]]:
        with self._connection() as conn:
            rows = conn.execute("SELECT * FROM job_sources ORDER BY created_at DESC, id").fetchall()
        return [self._public_source(dict(r)) for r in rows]

    def get_source(self, source_id: str) -> dict[str, Any] | None:
        with self._connection() as conn:
            row = conn.execute("SELECT * FROM job_sources WHERE id = ?", (source_id,)).fetchone()
        return self._public_source(dict(row)) if row else None

    def add_source(self, payload: dict[str, Any]) -> dict[str, Any]:
        name = _s(payload.get("name"))
        url = _s(payload.get("url"))
        if not name:
            raise ValueError("信息源名称不能为空")
        if not url:
            raise ValueError("信息源地址不能为空")
        if not (url.startswith(("http://", "https://")) or url.startswith("file://") or "://" not in url):
            raise ValueError("地址需是 http(s) 链接或本地文件路径")
        kind = _s(payload.get("kind") or "auto").lower()
        if kind not in ("auto", "json", "csv", "xlsx", "markdown", "html", "docs_qq"):
            raise ValueError("不支持的解析格式")
        sid = uuid.uuid4().hex[:10]
        now = _now()
        field_map = payload.get("field_map") or {}
        if not isinstance(field_map, dict):
            raise ValueError("字段映射必须是对象")
        with self._connection() as conn:
            conn.execute(
                "INSERT INTO job_sources (id, name, url, kind, enabled, field_map, created_at, updated_at) "
                "VALUES (?,?,?,?,?,?,?,?)",
                (sid, name, url, kind, 0 if payload.get("enabled") is False else 1,
                 json.dumps(field_map, ensure_ascii=False), now, now),
            )
        return self.get_source(sid)  # type: ignore[return-value]

    def update_source(self, source_id: str, payload: dict[str, Any]) -> dict[str, Any] | None:
        src = self.get_source(source_id)
        if not src:
            return None
        allowed = ("name", "url", "kind", "enabled", "field_map")
        updates = {k: v for k, v in payload.items() if k in allowed}
        if not updates:
            return src
        if "field_map" in updates:
            updates["field_map"] = json.dumps(updates["field_map"] or {}, ensure_ascii=False)
        if "enabled" in updates:
            updates["enabled"] = 0 if updates["enabled"] is False else 1
        updates["updated_at"] = _now()
        cols = ", ".join(f"{k} = ?" for k in updates)
        with self._connection() as conn:
            conn.execute(f"UPDATE job_sources SET {cols} WHERE id = ?", (*updates.values(), source_id))
        return self.get_source(source_id)

    def delete_source(self, source_id: str) -> bool:
        with self._connection() as conn:
            cur = conn.execute("DELETE FROM job_sources WHERE id = ?", (source_id,))
            conn.execute("DELETE FROM job_items WHERE source_id = ?", (source_id,))
        return cur.rowcount > 0

    @staticmethod
    def _public_source(row: dict[str, Any]) -> dict[str, Any]:
        try:
            row["field_map"] = json.loads(row.get("field_map") or "{}")
        except json.JSONDecodeError:
            row["field_map"] = {}
        row["enabled"] = bool(row.get("enabled", 1))
        return row

    # ---------- 拉取与解析 ----------
    def fetch_source(self, source_id: str, *, timeout: float = 20.0) -> dict[str, Any]:
        src = self.get_source(source_id)
        if not src:
            raise KeyError("信息源不存在")
        now = _now()
        try:
            if src["kind"] == "docs_qq":
                from .docs_sync import sync_docs
                rows = sync_docs(src["url"], field_map=src["field_map"])
            else:
                data = read_source_bytes(src["url"], timeout=timeout)
                rows = parse_rows(data, src["kind"], src["field_map"])
            stats = self.ingest_rows(rows, source_id=source_id, source_name=src["name"], discovered_at=now)
            self._set_source_status(source_id, now, "ok", "")
            return {"source": src["name"], "status": "ok", "error": "", **stats}
        except Exception as exc:  # noqa: BLE001
            msg = str(exc)
            self._set_source_status(source_id, now, "error", msg)
            return {"source": src["name"], "status": "error", "error": msg,
                    "total": 0, "added": 0, "duplicate": 0, "blocked": 0,
                    "dedup_applied": 0, "invalid": 0}

    def _set_source_status(self, source_id: str, now: str, status: str, error: str) -> None:
        with self._connection() as conn:
            conn.execute(
                "UPDATE job_sources SET last_fetched_at = ?, last_status = ?, last_error = ?, updated_at = ? WHERE id = ?",
                (now, status, error[:400], now, source_id),
            )

    def fetch_all(self, *, timeout: float = 20.0) -> list[dict[str, Any]]:
        return [self.fetch_source(s["id"], timeout=timeout)
                for s in self.list_sources() if s["enabled"]]

    def ingest_rows(self, rows: list[dict[str, Any]], *, source_id: str, source_name: str,
                    discovered_at: str | None = None) -> dict[str, int]:
        now = discovered_at or _now()
        blocked = set(self._blocked_norms())
        applied = self._applied_matchers()
        stats = {"total": len(rows), "added": 0, "duplicate": 0, "blocked": 0,
                 "dedup_applied": 0, "invalid": 0}
        with self._connection() as conn:
            seen = {r[0] for r in conn.execute("SELECT fingerprint FROM job_items").fetchall()}
            for row in rows:
                company = _s(row.get("company"))
                position = _s(row.get("position"))
                if not company or not position:
                    stats["invalid"] += 1
                    continue
                cn, pn, un = norm_company(company), norm_position(position), norm_url(row.get("url"))
                fp = fingerprint(company, position, _s(row.get("url")))
                src_upd = _s(row.get("source_updated_at"))
                if fp in seen:
                    # 重复项同步回填/刷新表内更新时间，便于已有库升级后按更新时间排序
                    if src_upd:
                        conn.execute(
                            "UPDATE job_items SET source_updated_at = ? WHERE fingerprint = ? AND source_updated_at <> ?",
                            (src_upd, fp, src_upd),
                        )
                    stats["duplicate"] += 1
                    continue
                seen.add(fp)
                reason = ""
                if cn in blocked:
                    reason = "blocked"
                elif _matches_applied(cn, pn, un, applied):
                    reason = "applied"
                conn.execute(
                    "INSERT INTO job_items (id, source_id, source_name, fingerprint, company, company_norm, "
                    "position, position_norm, url, url_norm, location, industry, job_type, referral_code, "
                    "note, source_updated_at, discovered_at, skip_reason) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                    (uuid.uuid4().hex[:12], source_id, source_name, fp, company, cn, position, pn,
                     _s(row.get("url")), un, _s(row.get("location")), _s(row.get("industry")),
                     _s(row.get("job_type")), _s(row.get("referral_code")), _s(row.get("note")),
                     src_upd, now, reason),
                )
                if reason == "blocked":
                    stats["blocked"] += 1
                elif reason == "applied":
                    stats["dedup_applied"] += 1
                else:
                    stats["added"] += 1
        return stats

    # ---------- 去重与屏蔽 ----------
    def _blocked_norms(self) -> list[str]:
        with self._connection() as conn:
            return [r[0] for r in conn.execute("SELECT company_norm FROM blocked_companies").fetchall()]

    def _applied_matchers(self) -> list[tuple[str, str, str]]:
        if not self.applications:
            return []
        try:
            records = self.applications.list(include_drafts=False)
        except TypeError:
            records = self.applications.list()
        return [(norm_company(r.get("company")), norm_position(r.get("position")),
                 norm_url(r.get("url"))) for r in records]

    def list_blocked(self) -> list[dict[str, Any]]:
        with self._connection() as conn:
            rows = conn.execute("SELECT * FROM blocked_companies ORDER BY created_at DESC").fetchall()
        return [dict(r) for r in rows]

    def block_company(self, company: str, reason: str = "不感兴趣") -> dict[str, Any]:
        cn = norm_company(company)
        if not cn:
            raise ValueError("公司名称不能为空")
        now = _now()
        with self._connection() as conn:
            conn.execute(
                "INSERT OR IGNORE INTO blocked_companies (company_norm, company, reason, created_at) VALUES (?,?,?,?)",
                (cn, _s(company), _s(reason) or "不感兴趣", now),
            )
        return {"company": _s(company), "company_norm": cn, "reason": _s(reason) or "不感兴趣"}

    def unblock_company(self, company_norm: str) -> bool:
        with self._connection() as conn:
            cur = conn.execute("DELETE FROM blocked_companies WHERE company_norm = ?", (company_norm,))
            conn.execute(
                "UPDATE job_items SET skip_reason = '' WHERE company_norm = ? AND skip_reason = 'blocked'",
                (company_norm,),
            )
        return cur.rowcount > 0

    def get_job(self, job_id: str) -> dict[str, Any] | None:
        with self._connection() as conn:
            row = conn.execute("SELECT * FROM job_items WHERE id = ?", (job_id,)).fetchone()
        return dict(row) if row else None

    # ---------- 推荐（支持多维筛选 + 画像匹配打分 + 排序） ----------
    def recommendations(
        self,
        q: str = "",
        limit: int = 100,
        offset: int = 0,
        *,
        location: str = "",
        industry: str = "",
        job_type: str = "",
        source_id: str = "",
        has_referral: bool = False,
        has_url: bool = False,
        sort: str = "latest",
        target_cities: list[str] | None = None,
        target_roles: list[str] | None = None,
        target_companies: list[str] | None = None,
    ) -> dict[str, Any]:
        blocked = set(self._blocked_norms())
        applied = self._applied_matchers()
        kw_tokens = [t for t in re.split(r"\s+", _s(q).lower()) if t]
        loc_list = [x.strip().lower() for x in re.split(r"[,，]", _s(location)) if x.strip()]
        ind_list = [x.strip().lower() for x in re.split(r"[,，]", _s(industry)) if x.strip()]
        type_list = [x.strip().lower() for x in re.split(r"[,，]", _s(job_type)) if x.strip()]
        src_list = [x.strip() for x in re.split(r"[,，]", _s(source_id)) if x.strip()]

        city_prefs = [re.sub(r"[省市]$", "", _s(c)).lower() for c in (target_cities or []) if _s(c)]
        role_prefs = [_s(r).lower() for r in (target_roles or []) if _s(r)]
        comp_prefs = [norm_company(c) for c in (target_companies or []) if _s(c)]

        with self._connection() as conn:
            rows = conn.execute(
                "SELECT * FROM job_items ORDER BY discovered_at DESC, rowid DESC"
            ).fetchall()

        available: list[dict[str, Any]] = []
        filtered_applied = 0
        filtered_blocked = 0
        loc_counts: dict[str, int] = {}
        ind_counts: dict[str, int] = {}
        type_counts: dict[str, int] = {}
        src_counts: dict[str, tuple[str, int]] = {}

        for r in rows:
            d = dict(r)
            if d["registered_at"] or d["skip_reason"] == "applied" or _matches_applied(
                d["company_norm"], d["position_norm"], d["url_norm"], applied
            ):
                filtered_applied += 1
                continue
            if d["company_norm"] in blocked or d["skip_reason"] == "blocked":
                filtered_blocked += 1
                continue

            # 统计可用池的分面选项
            for part in re.split(r"[/、,，\s]+", _s(d.get("location"))):
                part = re.sub(r"市$", "", part.strip())
                if 2 <= len(part) <= 8:
                    loc_counts[part] = loc_counts.get(part, 0) + 1
            ind_val = _s(d.get("industry"))
            if ind_val:
                ind_counts[ind_val] = ind_counts.get(ind_val, 0) + 1
            jt_val = _s(d.get("job_type"))
            if jt_val:
                type_counts[jt_val] = type_counts.get(jt_val, 0) + 1
            sid = _s(d.get("source_id"))
            if sid:
                sname, scnt = src_counts.get(sid, (_s(d.get("source_name")) or sid, 0))
                src_counts[sid] = (sname, scnt + 1)

            # 计算职位与个人求职意向的匹配分
            score = 0
            reasons: list[str] = []
            pos_blob = f"{d['position']} {d['industry']} {d['note']}".lower()
            loc_blob = _s(d.get("location")).lower()
            if comp_prefs and any(cp and cp in d["company_norm"] for cp in comp_prefs):
                score += 4
                reasons.append("目标公司")
            if role_prefs:
                for rp in role_prefs:
                    rp_parts = [p for p in re.split(r"[/、,，\s]+", rp) if len(p) >= 2] or [rp]
                    if any(p in pos_blob for p in rp_parts):
                        score += 4
                        reasons.append("意向岗位")
                        break
            if city_prefs and any(cp and cp in loc_blob for cp in city_prefs):
                score += 3
                reasons.append("意向城市")
            if _s(d.get("referral_code")):
                score += 1
            d["match_score"] = score
            d["match_reasons"] = reasons
            available.append(d)

        items: list[dict[str, Any]] = []
        for d in available:
            if loc_list and not any(lq in _s(d.get("location")).lower() for lq in loc_list):
                continue
            if ind_list and not any(iq in _s(d.get("industry")).lower() for iq in ind_list):
                continue
            if type_list and not any(tq in _s(d.get("job_type")).lower() for tq in type_list):
                continue
            if src_list and _s(d.get("source_id")) not in src_list:
                continue
            if has_referral and not _s(d.get("referral_code")):
                continue
            if has_url and not _s(d.get("url")):
                continue
            if kw_tokens:
                hay = " ".join((d["company"], d["position"], d["location"],
                                d["industry"], d["job_type"], d["note"], d["referral_code"])).lower()
                if not all(t in hay for t in kw_tokens):
                    continue
            items.append(d)

        if sort == "match":
            items.sort(
                key=lambda d: (d.get("match_score", 0), d.get("source_updated_at") or d.get("discovered_at") or ""),
                reverse=True,
            )
        else:
            items.sort(key=lambda d: d.get("source_updated_at") or d.get("discovered_at") or "", reverse=True)

        total = len(items)
        return {
            "items": items[offset:offset + max(1, min(limit, 500))],
            "total": total,
            "facets": {
                "locations": [k for k, _ in sorted(loc_counts.items(), key=lambda x: x[1], reverse=True)[:24]],
                "industries": [k for k, _ in sorted(ind_counts.items(), key=lambda x: x[1], reverse=True)[:20]],
                "job_types": [k for k, _ in sorted(type_counts.items(), key=lambda x: x[1], reverse=True)[:12]],
                "sources": [{"id": sid, "name": sname, "count": scnt} for sid, (sname, scnt) in src_counts.items()],
            },
            "stats": {
                "total_collected": len(rows),
                "blocked_companies": len(blocked),
                "dedup_applied": filtered_applied,
                "dedup_blocked": filtered_blocked,
            },
        }

    # ---------- 半自动投递辅助 ----------
    def apply_assist(self, job_id: str, resume_id: str = "", resume_version: int | None = None) -> dict[str, Any]:
        job = self.get_job(job_id)
        if not job:
            raise KeyError("职位不存在")
        resume = None
        resumes = self.resumes.list_resumes() if self.resumes else []
        if resume_id:
            resume = self.resumes.get_resume(resume_id, include_versions=False) if self.resumes else None
        elif resumes:
            resume = resumes[0]
        resume_label = ""
        if resume:
            ver = resume_version or resume.get("current_version")
            resume_label = f"{resume.get('title', '')} v{ver}" if ver else str(resume.get("title", ""))
        parts = []
        if job.get("referral_code"):
            parts.append(f"内推码：{job['referral_code']}")
        if resume_label:
            parts.append(f"简历版本：{resume_label}")
        parts.append(f"应聘：{job['company']} · {job['position']}")
        return {
            "job": job,
            "url": job.get("url") or "",
            "resume": {"id": resume.get("id") if resume else "", "title": resume.get("title") if resume else "",
                       "version": resume_version or (resume.get("current_version") if resume else None),
                       "label": resume_label} if resume else None,
            "clipboard": "\n".join(parts),
            "checklist": [
                "在内置浏览器打开招聘链接，确认岗位与工作地点",
                "点「一键填表」自动填入个人信息并上传简历附件，核对后手动提交",
                "提交后点「已投递登记」，自动回填并反喂去重",
            ],
        }

    def register_application(self, job_id: str, payload: dict[str, Any] | None = None) -> dict[str, Any]:
        job = self.get_job(job_id)
        if not job:
            raise KeyError("职位不存在")
        if not self.applications:
            raise ValueError("未接入投递追踪存储")
        data = dict(payload or {})
        body = {
            "company": data.get("company") or job["company"],
            "position": data.get("position") or job["position"],
            "url": data.get("url") or job["url"],
            "channel": data.get("channel") or "官网",
            "applied_at": data.get("applied_at") or datetime.now().strftime("%Y-%m-%d"),
            "resume_id": data.get("resume_id") or "",
            "resume_version": data.get("resume_version"),
            "note": data.get("note") or f"来自职位推荐 · {job['source_name']}",
        }
        app = self.applications.create(body, source="job_recommend")
        with self._connection() as conn:
            conn.execute(
                "UPDATE job_items SET registered_at = ?, application_id = ?, skip_reason = 'applied' WHERE id = ?",
                (_now(), app["id"], job_id),
            )
        return app


def _matches_applied(cn: str, pn: str, un: str, applied: list[tuple[str, str, str]]) -> bool:
    if not cn:
        return False
    for ac, ap, au in applied:
        if un and au and un == au:
            return True
        if ac == cn and (not ap or not pn or ap == pn):
            return True
    return False


def read_source_bytes(url: str, *, timeout: float = 20.0) -> bytes:
    """拉取 http(s) 或本地文件（相对项目根/绝对路径）的原始字节。"""
    if url.startswith("file://"):
        path = Path(url[7:])
    elif "://" not in url:
        path = Path(url)
        if not path.is_absolute():
            path = ROOT / path
    else:
        if not url.startswith(("http://", "https://")):
            raise ValueError("仅支持 http(s) 链接或本地文件路径")
        req = urllib.request.Request(url, headers={"User-Agent": "career-hub/1.0"})
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return resp.read()
    if not path.is_file():
        raise FileNotFoundError(f"本地文件不存在：{path}")
    return path.read_bytes()


def read_source(url: str, *, timeout: float = 20.0) -> str:
    """拉取 http(s) 或本地文本内容。"""
    return read_source_bytes(url, timeout=timeout).decode("utf-8-sig", errors="replace")


def parse_rows(data: str | bytes, kind: str = "auto",
               field_map: dict[str, str] | None = None) -> list[dict[str, Any]]:
    """把 JSON / CSV / XLSX / Markdown 表格 / HTML 表格解析成标准职位字段列表。"""
    kind = (kind or "auto").lower()
    is_xlsx = kind == "xlsx" or (
        kind == "auto" and isinstance(data, (bytes, bytearray)) and data[:4] == b"PK\x03\x04"
    )
    if is_xlsx:
        if not isinstance(data, (bytes, bytearray)):
            raise ValueError("XLSX 解析需要文件原始字节，请指定本地 .xlsx 文件或二进制链接")
        raw = _parse_xlsx_table(bytes(data))
    else:
        text = (data.decode("utf-8-sig", errors="replace")
                if isinstance(data, (bytes, bytearray)) else (data or "")).lstrip("\ufeff").strip()
        if not text:
            return []
        if kind == "auto":
            if text.startswith(("[", "{")):
                kind = "json"
            elif "<table" in text.lower():
                kind = "html"
            elif re.search(r"^\s*\|.*\|\s*$", text, re.M):
                kind = "markdown"
            else:
                kind = "csv"
        raw = _parse_text_rows(text, kind)
    return [_normalize_row(r, field_map or {}) for r in raw]


def _parse_text_rows(text: str, kind: str) -> list[dict[str, Any]]:
    if kind == "json":
        data = json.loads(text)
        if isinstance(data, dict):
            data = next((v for v in data.values() if isinstance(v, list)), [])
        if not isinstance(data, list):
            raise ValueError("JSON 职位数据应为数组，或包含数组字段的对象")
        return [dict(x) for x in data if isinstance(x, dict)]
    if kind == "csv":
        dialect = "excel-tab" if "\t" in text.splitlines()[0] else "excel"
        return [dict(r) for r in csv.DictReader(io.StringIO(text), dialect=dialect)]
    if kind == "markdown":
        return _parse_markdown_table(text)
    if kind == "html":
        return _parse_html_table(text)
    raise ValueError("不支持的解析格式")


_NS_MAIN = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
_NS_REL = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
_URL_HEADER_HINTS = ("链接", "网址", "url", "link", "href")


def _xlsx_col_index(ref: str) -> int:
    """Excel 列引用（如 A / AA）转 0 基列号。"""
    m = re.match(r"([A-Za-z]+)", ref or "")
    if not m:
        return 0
    n = 0
    for ch in m.group(1).upper():
        n = n * 26 + ord(ch) - 64
    return max(0, n - 1)


def _parse_xlsx_table(data: bytes) -> list[dict[str, Any]]:
    """零依赖解析 XLSX 首张工作表（含共享字符串与单元格超链接）。"""
    try:
        zf = zipfile.ZipFile(io.BytesIO(data))
    except zipfile.BadZipFile as exc:
        raise ValueError("XLSX 文件损坏或不是有效的 Excel 文件") from exc
    with zf:
        names = set(zf.namelist())
        ns = {"m": _NS_MAIN}
        shared: list[str] = []
        if "xl/sharedStrings.xml" in names:
            root = ET.fromstring(zf.read("xl/sharedStrings.xml"))
            shared = ["".join(t.text or "" for t in si.findall(".//m:t", ns))
                      for si in root.findall("m:si", ns)]

        # 定位第一张工作表（优先按 workbook.xml 的关系表）
        sheet_path = "xl/worksheets/sheet1.xml"
        if "xl/workbook.xml" in names:
            wb = ET.fromstring(zf.read("xl/workbook.xml"))
            sheets = wb.findall(".//m:sheet", ns)
            rid = sheets[0].get(f"{{{_NS_REL}}}id") if sheets else None
            rels_path = "xl/_rels/workbook.xml.rels"
            if rid and rels_path in names:
                for rel in ET.fromstring(zf.read(rels_path)):
                    if rel.get("Id") == rid:
                        target = (rel.get("Target") or "").lstrip("/")
                        sheet_path = target if target.startswith("xl/") else posixpath.normpath(posixpath.join("xl", target))
                        break
        if sheet_path not in names:
            raise ValueError("XLSX 中找不到工作表")

        # 读取工作表超链接关系（腾讯文档导出的招聘链接常以单元格超链接形式存在）
        link_targets: dict[str, str] = {}
        sheet_rels = posixpath.join(posixpath.dirname(sheet_path), "_rels",
                                    posixpath.basename(sheet_path) + ".rels")
        if sheet_rels in names:
            for rel in ET.fromstring(zf.read(sheet_rels)):
                if rel.get("Target"):
                    link_targets[rel.get("Id", "")] = rel.get("Target", "")

        sheet = ET.fromstring(zf.read(sheet_path))
        hyperlinks_by_row: dict[int, list[tuple[int, str]]] = {}
        for hl in sheet.findall(".//m:hyperlink", ns):
            rid = hl.get(f"{{{_NS_REL}}}id")
            target = link_targets.get(rid, "")
            if not target:
                continue
            ref = hl.get("ref", "")
            m = re.search(r"(\d+)$", ref)
            line_no = int(m.group(1)) if m else 0
            hyperlinks_by_row.setdefault(line_no, []).append((_xlsx_col_index(ref), target))

        raw_rows: list[tuple[dict[int, str], list[tuple[int, str]]]] = []
        for row in sheet.findall(".//m:sheetData/m:row", ns):
            cells: dict[int, str] = {}
            for c in row.findall("m:c", ns):
                idx = _xlsx_col_index(c.get("r", ""))
                ctype = c.get("t")
                if ctype == "inlineStr":
                    val = "".join(t.text or "" for t in c.findall(".//m:t", ns))
                else:
                    v = c.find("m:v", ns)
                    raw = (v.text or "") if v is not None else ""
                    val = shared[int(raw)] if ctype == "s" and raw.isdigit() else raw
                if val:
                    cells[idx] = val.strip()
            line_no = int(row.get("r") or 0) or len(raw_rows) + 1
            raw_rows.append((cells, hyperlinks_by_row.get(line_no, [])))

        if not raw_rows:
            return []
        header_cells = raw_rows[0][0]
        width = max(header_cells.keys(), default=-1) + 1
        headers = [header_cells.get(i, "") for i in range(width)]
        out: list[dict[str, Any]] = []
        for cells, links in raw_rows[1:]:
            row = {headers[i]: cells.get(i, "") for i in range(width) if headers[i]}
            for idx, target in links:
                header = headers[idx] if idx < len(headers) else ""
                if header and any(h in header.lower() for h in _URL_HEADER_HINTS):
                    row[header] = target
                elif not row.get("链接"):
                    row["链接"] = target
            if any(row.values()):
                out.append(row)
        return out


def _parse_markdown_table(text: str) -> list[dict[str, Any]]:
    lines = [l.strip() for l in text.splitlines() if l.strip().startswith("|")]
    if len(lines) < 3:
        return []
    def cells(line: str) -> list[str]:
        return [c.strip() for c in line.strip("|").split("|")]
    header = cells(lines[0])
    start = 1 if re.fullmatch(r"[|\s:\-]+", lines[1]) else 0
    out = []
    for line in lines[start + 1:]:
        vals = cells(line)
        if any(vals):
            out.append(dict(zip(header, vals)))
    return out


def _parse_html_table(text: str) -> list[dict[str, Any]]:
    try:
        from bs4 import BeautifulSoup
    except ImportError as exc:
        raise ValueError("解析 HTML 表格需要安装 beautifulsoup4") from exc
    soup = BeautifulSoup(text, "html.parser")
    out = []
    for table in soup.find_all("table"):
        headers = [th.get_text(" ", strip=True) for th in table.find_all("th")]
        for tr in table.find_all("tr"):
            tds = [td.get_text(" ", strip=True) for td in tr.find_all("td")]
            if not tds:
                continue
            out.append(dict(zip(headers, tds)) if headers else {f"col{i}": v for i, v in enumerate(tds)})
    return out


def _normalize_row(row: dict[str, Any], field_map: dict[str, str]) -> dict[str, Any]:
    lowered = {_s(k).lower(): v for k, v in row.items() if k is not None}
    out: dict[str, Any] = {}
    for field, aliases in FIELD_ALIASES.items():
        keys = ([field_map[field]] if field in field_map and field_map[field] else []) + list(aliases)
        value = ""
        for key in keys:
            if key in row and _s(row[key]):
                value = row[key]
                break
            if _s(key).lower() in lowered and _s(lowered[_s(key).lower()]):
                value = lowered[_s(key).lower()]
                break
        out[field] = _s(value)
    return out
