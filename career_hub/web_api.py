"""career-hub 本地 Web 服务（FastAPI）。

只监听 127.0.0.1，数据全部在本机；牛客采集在 Web 侧强制保守参数。
"""

from __future__ import annotations

import asyncio
import base64
import json
import queue
import re
import threading
from contextlib import asynccontextmanager
from collections import Counter
from datetime import datetime
from pathlib import Path
from typing import Any, Callable, Literal

from fastapi import FastAPI, HTTPException, Query, Request, Response
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from .agent import ChatAgent, WRITE_TOOLS, attach_cards_to_messages
from .apply_browser import ApplyBrowser, BrowserUnavailable
from .applications import CHANNELS, OUTCOME_LABELS, STAGES, ApplicationStore
from .autofill import (
    DEFAULT_PROFILE_PATH as DEFAULT_AUTOFILL_PROFILE_PATH,
    PROFILE_FIELDS,
    load_profile as load_autofill_profile,
    profile_ready,
    save_profile as save_autofill_profile,
)
from .chat_store import DEFAULT_CHAT_DB, ChatStore
from .classifier import is_promotional_post, season_group
from .diagnostician import diagnose
from .extension_fill import build_jah_sync_payload, extract_resume_sections, plan_field_values
from .jobs import DEFAULT_JOBS_DB, JobStore, _now
from .llm_config import DEFAULT_CONFIG_PATH, clear_api_key, load_config, save_config
from .mcp_server import MCPServer
from .ocr import OcrUnavailable
from .pipeline import run_export, run_import, run_nowcoder, run_ocr, run_refresh_images
from .profile import Profile, match_post, options_from_posts, suggest_from_favorites
from .resume_builder import build_resume, list_styles
from .resume_pdf import PdfError, PdfUnavailable, extract_pdf
from .resume_pdf_export import PdfExportError, render_resume_pdf
from .resume_store import ResumeStore
from .richtext import ensure_images_in_markdown, markdown_to_html, strip_markdown
from .scheduler import AutoUpdateScheduler, DEFAULT_SCHEDULER_PATH, TASKS
from .screen_capture import capture_and_extract
from .store import Store

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_DB = ROOT / "data" / "career_hub.db"
DEFAULT_RESUME_DB = ROOT / "data" / "resumes.db"
DEFAULT_EXPORT_DIR = ROOT / "data" / "exports"
DEFAULT_RAW_DIR = ROOT / "data" / "raw"
DIST_DIR = ROOT / "web" / "dist"


class ImportRequest(BaseModel):
    paths: list[str] = Field(..., min_length=1)


class NowcoderRequest(BaseModel):
    query: str = "后端 面经"
    pages: int = Field(1, ge=1, le=2)
    max_details: int = Field(6, ge=1, le=10)
    max_requests: int = Field(12, ge=1, le=16)
    delay: float = Field(2.0, ge=2.0, le=10.0)
    no_tag: bool = False


class ResumeCreate(BaseModel):
    title: str = "我的简历"
    content: str = Field(..., min_length=10)
    target_role: str = ""
    note: str = "初始版本"


class ResumeVersionSave(BaseModel):
    content: str = Field(..., min_length=10)
    note: str = ""
    title: str | None = None
    target_role: str | None = None


class RollbackRequest(BaseModel):
    version: int = Field(..., ge=1)
    note: str = ""


class DiagnoseRequest(BaseModel):
    content: str | None = None
    resume_id: str | None = None
    version: int | None = None
    target_role: str = ""
    save_version: bool = False


class GenerateRequest(BaseModel):
    content: str | None = None
    resume_id: str | None = None
    version: int | None = None
    style_id: str = "backend-impact"
    target_role: str = ""


class ProfileRequest(BaseModel):
    target_roles: list[str] = Field(default_factory=list)
    tech_stack: list[str] = Field(default_factory=list)
    companies: list[str] = Field(default_factory=list)
    seasons: list[str] = Field(default_factory=list)
    content_types: list[str] = Field(default_factory=list)
    keywords: list[str] = Field(default_factory=list)


class ApplicationCreate(BaseModel):
    company: str = ""
    position: str = ""
    channel: str = ""
    applied_at: str = ""
    resume_id: str = ""
    resume_version: int | None = None
    note: str = ""
    url: str = ""


class ApplicationUpdate(BaseModel):
    company: str | None = None
    position: str | None = None
    channel: str | None = None
    applied_at: str | None = None
    resume_id: str | None = None
    resume_version: int | None = None
    note: str | None = None
    url: str | None = None
    outcome: str | None = None
    needs_review: bool | None = None
    kind: str | None = None
    signal_action: str | None = None
    signal_stage: str | None = None


class ApplicationAdvance(BaseModel):
    stage: str | None = None
    date: str | None = None
    note: str = ""


class ApplicationFail(BaseModel):
    date: str | None = None
    note: str = ""


class ApplicationsImport(BaseModel):
    csv_text: str


class CaptureRequest(BaseModel):
    text: str | None = None


class ChatConfigRequest(BaseModel):
    provider: str | None = None
    base_url: str | None = None
    model: str | None = None
    api_key: str | None = None
    temperature: float | None = None
    timeout: float | None = None
    clear_api_key: bool = False


class ChatMessageRequest(BaseModel):
    message: str = Field(..., min_length=1)


class ChatConfirmRequest(BaseModel):
    approved: bool = True


class JobSourceRequest(BaseModel):
    name: str | None = None
    url: str | None = None
    kind: str | None = None
    enabled: bool | None = None
    field_map: dict[str, str] | None = None


class JobBlockRequest(BaseModel):
    company: str = Field(..., min_length=1)
    reason: str | None = None


class JobDocsSyncRequest(BaseModel):
    url: str = "https://docs.qq.com/smartsheet/DZkdPVGtGb1ZvaG5R?tab=t00i2h"
    name: str = "腾讯文档·实习&校招信息汇总"


class JobRegisterRequest(BaseModel):
    company: str | None = None
    position: str | None = None
    url: str | None = None
    channel: str | None = None
    applied_at: str | None = None
    resume_id: str | None = None
    resume_version: int | None = None
    note: str | None = None


class AutofillProfileRequest(BaseModel):
    name: str = ""
    gender: str = ""
    phone: str = ""
    email: str = ""
    birthday: str = ""
    political_status: str = ""
    wechat: str = ""
    ethnicity: str = ""
    hometown: str = ""
    id_card: str = ""
    school: str = ""
    major: str = ""
    degree: str = ""
    graduation_year: str = ""
    target_city: str = ""
    current_city: str = ""
    target_position: str = ""
    referral_code: str = ""
    available_time: str = ""
    github: str = ""
    self_evaluation: str = ""
    hobbies: str = ""
    resume_id: str = ""
    basic_extra_fields: dict[str, str] = Field(default_factory=dict)
    custom_fields: dict[str, str] = Field(default_factory=dict)
    custom_sections: list[dict[str, Any]] = Field(default_factory=list)
    education: list[dict[str, Any]] = Field(default_factory=list)
    experience: list[dict[str, Any]] = Field(default_factory=list)
    projects: list[dict[str, Any]] = Field(default_factory=list)
    awards: list[dict[str, Any]] = Field(default_factory=list)
    certifications: list[dict[str, Any]] = Field(default_factory=list)
    skills: list[str] = Field(default_factory=list)


class ResumeExportPdfRequest(BaseModel):
    content: str = Field(..., min_length=10)
    title: str = ""
    target_role: str = ""
    include_photo: bool = True


class ResumeVersionExportPdfRequest(BaseModel):
    attach: bool = True
    include_photo: bool = True


class ExtensionPlanRequest(BaseModel):
    url: str = ""
    title: str = ""
    controls: list[dict[str, Any]] = Field(default_factory=list)
    use_llm: bool = True
    section_hint: str = ""


class ExtensionRegisterRequest(BaseModel):
    company: str = ""
    position: str = ""
    url: str = ""
    channel: str = "官网"
    applied_at: str = ""
    note: str = ""


class ExtensionLearnRequest(BaseModel):
    fields: list[dict[str, Any]] = Field(default_factory=list)
    overwrite: bool = False


class ScheduleUpdateRequest(BaseModel):
    enabled: bool | None = None
    interval_minutes: int | None = None
    queries: list[str] | str | None = None
    max_details: int | None = None
    max_requests: int | None = None
    delay: float | None = None
    no_tag: bool | None = None
    sync_docs: bool | None = None


def create_app(db_path: Path = DEFAULT_DB, resume_db_path: Path = DEFAULT_RESUME_DB,
               export_dir: Path = DEFAULT_EXPORT_DIR, raw_dir: Path = DEFAULT_RAW_DIR,
               chat_db_path: Path = DEFAULT_CHAT_DB,
               llm_config_path: Path = DEFAULT_CONFIG_PATH,
               jobs_db_path: Path = DEFAULT_JOBS_DB,
               autofill_profile_path: Path = DEFAULT_AUTOFILL_PROFILE_PATH,
               scheduler_path: Path = DEFAULT_SCHEDULER_PATH,
               start_scheduler: bool = True) -> FastAPI:
    store = Store(db_path)
    resumes = ResumeStore(resume_db_path)
    apps = ApplicationStore(resume_db_path, resumes=resumes)
    chat_store = ChatStore(chat_db_path)
    jobs = JobStore(jobs_db_path, applications=apps, resumes=resumes)
    apply_browser = ApplyBrowser()
    mcp = MCPServer(
        store=store, resumes=resumes, export_dir=export_dir, raw_dir=raw_dir,
        apps=apps, jobs=jobs, autofill_profile_path=autofill_profile_path,
    )

    def _run_scheduled_posts(cfg: dict[str, Any]) -> dict[str, Any]:
        result = run_nowcoder(
            store,
            queries=list(cfg.get("queries") or ["后端 面经"]),
            pages=1,
            max_details=int(cfg.get("max_details") or 6),
            delay=float(cfg.get("delay") or 2.0),
            max_requests=int(cfg.get("max_requests") or 12),
            tag_id=None if cfg.get("no_tag") else 818,
            raw_dir=raw_dir,
        )
        run_export(store, export_dir)
        stopped = f"（停止：{result['stopped_reason']}）" if result.get("stopped_reason") else ""
        return {
            "status": "ok",
            "summary": (
                f"候选 {result.get('candidates', 0)} / 新增 {result.get('inserted', 0)} / "
                f"请求 {result.get('requests', 0)} 次{stopped}"
            ),
        }

    def _run_scheduled_jobs(cfg: dict[str, Any]) -> dict[str, Any]:
        include_docs = bool(cfg.get("sync_docs", True))
        sources = [
            s for s in jobs.list_sources()
            if s["enabled"] and (include_docs or s["kind"] != "docs_qq")
        ]
        if not sources:
            return {"status": "skipped", "summary": "没有已启用的信息源可更新"}
        results = [jobs.fetch_source(s["id"]) for s in sources]
        ok_n = sum(1 for r in results if r.get("status") == "ok")
        err_n = len(results) - ok_n
        added = sum(int(r.get("added") or 0) for r in results)
        dup = sum(int(r.get("duplicate") or 0) for r in results)
        status = "ok" if ok_n > 0 else "error"
        tail = f"，失败 {err_n} 个" if err_n else ""
        return {
            "status": status,
            "summary": f"已拉取 {ok_n}/{len(results)} 个源，新增 {added} 条 / 重复 {dup} 条{tail}",
        }

    scheduler = AutoUpdateScheduler(
        config_path=scheduler_path,
        runners={"posts": _run_scheduled_posts, "jobs": _run_scheduled_jobs},
    )

    @asynccontextmanager
    async def lifespan(_app: FastAPI):
        if start_scheduler:
            scheduler.start()
        try:
            yield
        finally:
            scheduler.stop()

    app = FastAPI(title="career-hub", version="1.0.0", lifespan=lifespan)
    app.state.store = store
    app.state.resumes = resumes
    app.state.apps = apps
    app.state.chat_store = chat_store
    app.state.jobs = jobs
    app.state.apply_browser = apply_browser
    app.state.mcp = mcp
    app.state.scheduler = scheduler
    app.state.ui_clients: set[asyncio.Queue[dict[str, Any]]] = set()
    app.state.llm_config_path = llm_config_path
    app.state.autofill_profile_path = autofill_profile_path
    app.state.export_dir = export_dir
    app.state.raw_dir = raw_dir

    app.add_middleware(
        CORSMiddleware,
        allow_origins=["http://127.0.0.1:5173", "http://localhost:5173"],
        allow_origin_regex=r"^(chrome|edge)-extension://.*$",
        allow_methods=["*"],
        allow_headers=["*"],
    )

    def _visible_posts() -> list[Any]:
        """查询口径统一：推广帖只在查询时隐藏，health/stats/画像/列表/详情都按同一份集合算。"""
        return [p for p in store.load_posts() if not is_promotional_post(p)]

    @app.get("/api/health")
    def health() -> dict[str, Any]:
        return {"status": "ok", "posts": len(_visible_posts())}

    @app.get("/api/ui/events")
    async def ui_events(request: Request) -> StreamingResponse:
        """前端页签保活与远程导航通道（用于快捷键悬浮窗 / 托盘在已有标签页内跳转）。"""
        q: asyncio.Queue[dict[str, Any]] = asyncio.Queue(maxsize=16)
        app.state.ui_clients.add(q)

        async def stream():
            try:
                yield "event: ready\ndata: {}\n\n"
                while True:
                    if await request.is_disconnected():
                        break
                    try:
                        payload = await asyncio.wait_for(q.get(), timeout=25.0)
                        ev = payload.get("event") or "navigate"
                        data = json.dumps(payload.get("data") or {}, ensure_ascii=False)
                        yield f"event: {ev}\ndata: {data}\n\n"
                    except asyncio.TimeoutError:
                        yield ": ping\n\n"
            finally:
                app.state.ui_clients.discard(q)

        return StreamingResponse(
            stream(),
            media_type="text/event-stream",
            headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
        )

    @app.post("/api/ui/navigate")
    async def ui_navigate(payload: dict[str, Any] | None = None) -> dict[str, Any]:
        tab = str((payload or {}).get("tab") or "posts").strip().lower()
        delivered = 0
        for q in list(app.state.ui_clients):
            try:
                q.put_nowait({"event": "navigate", "data": {"tab": tab}})
                delivered += 1
            except asyncio.QueueFull:
                pass
        return {"delivered": delivered, "tab": tab}

    @app.get("/api/stats")
    def stats() -> dict[str, Any]:
        data = store.stats()
        posts = _visible_posts()
        data["posts"] = len(posts)
        data["content_type"] = dict(Counter(p.content_type for p in posts))
        data["job_tracks"] = dict(Counter(t for p in posts for t in p.job_tracks))
        data["tech_stack"] = dict(Counter(t for p in posts for t in p.tech_stack))
        data["companies"] = dict(Counter(c for p in posts for c in p.companies))
        data["seasons"] = dict(Counter(s for p in posts for s in p.seasons))
        data["season_groups"] = dict(Counter(season_group(p.seasons) for p in posts))
        data["favorites"] = len(set(store.favorites()) & {p.fingerprint for p in posts})
        data["with_images"] = sum(1 for p in posts if p.images)
        data["needs_ocr"] = sum(1 for p in posts if p.needs_ocr)
        return data

    def _current_profile() -> Profile:
        return Profile.from_dict(store.load_profile())

    @app.get("/api/profile")
    def get_profile() -> dict[str, Any]:
        posts = _visible_posts()
        profile = _current_profile()
        matched = 0 if profile.is_empty else sum(1 for p in posts if match_post(p, profile)["matched"])
        return {
            "profile": profile.to_dict(),
            "is_empty": profile.is_empty,
            "matched_posts": matched,
            "suggestions": suggest_from_favorites(posts, store.favorites(), profile),
            "options": options_from_posts(posts),
        }

    @app.put("/api/profile")
    def put_profile(req: ProfileRequest) -> dict[str, Any]:
        data = Profile.from_dict(req.model_dump()).to_dict()
        data["updated_at"] = datetime.now().isoformat(timespec="seconds")
        store.save_profile(data)
        profile = Profile.from_dict(data)
        posts = _visible_posts()
        matched = 0 if profile.is_empty else sum(1 for p in posts if match_post(p, profile)["matched"])
        return {"profile": profile.to_dict(), "is_empty": profile.is_empty, "matched_posts": matched}

    @app.get("/api/posts")
    def list_posts(
        content_type: str = "",
        track: str = "",
        tech: str = "",
        company: str = "",
        season: str = "",
        favorites_only: bool = False,
        matched_only: bool = False,
        min_match: str = "",
        sort: str = "latest",
        q: str = "",
        limit: int = Query(50, ge=1, le=200),
        offset: int = Query(0, ge=0),
    ) -> dict[str, Any]:
        posts = _visible_posts()
        favs = set(store.favorites()) if favorites_only else set()
        profile = _current_profile()
        profile_active = not profile.is_empty
        q_tokens = [t for t in re.split(r"\s+", q.strip().lower()) if t]
        ct_list = [x.strip() for x in re.split(r"[,，]", content_type) if x.strip()]
        track_list = [x.strip() for x in re.split(r"[,，]", track) if x.strip()]
        tech_list = [x.strip() for x in re.split(r"[,，]", tech) if x.strip()]
        comp_list = [x.strip() for x in re.split(r"[,，]", company) if x.strip()]
        season_list = [x.strip() for x in re.split(r"[,，]", season) if x.strip()]
        filtered = []
        for p in posts:
            if ct_list and p.content_type not in ct_list:
                continue
            if track_list and not any(t in p.job_tracks for t in track_list):
                continue
            if tech_list and not any(t in p.tech_stack for t in tech_list):
                continue
            if comp_list and not any(c in p.companies for c in comp_list):
                continue
            if season_list and season_group(p.seasons) not in season_list:
                continue
            if favorites_only and p.fingerprint not in favs:
                continue
            if q_tokens:
                hay = (p.title + " " + p.content + " " + " ".join(p.companies) + " " + " ".join(p.tech_stack)).lower()
                if not all(t in hay for t in q_tokens):
                    continue
            m = match_post(p, profile) if profile_active else None
            if matched_only and not (m and m["matched"]):
                continue
            if min_match == "strong" and not (m and m["level"] == "强"):
                continue
            if min_match == "mid" and not (m and m["level"] in ("强", "中")):
                continue
            filtered.append((p, m))
        if sort == "match" and profile_active:
            filtered.sort(key=lambda pair: (pair[1]["score"] if pair[1] else 0, pair[1]["percent"] if pair[1] else 0), reverse=True)
        total = len(filtered)
        page = filtered[offset:offset + limit]
        # 列表不返回超长正文，详情页单独取；match 为画像匹配结果（未设画像时为 null）
        items = []
        for p, m in page:
            d = p.to_dict()
            # 预览去掉 Markdown 语法并压成单行，避免卡片上出现 ### / ![..] / | --- |
            d["content_preview"] = " ".join(strip_markdown(d["content"]).split())[:260]
            d["content"] = ""
            d["match"] = m
            items.append(d)
        return {"total": total, "items": items}

    @app.get("/api/posts/{fingerprint}")
    def post_detail(fingerprint: str) -> dict[str, Any]:
        profile = _current_profile()
        for p in store.load_posts():
            if p.fingerprint == fingerprint:
                data = p.to_dict()
                # 富文本/纯文本统一渲染为安全 HTML 供详情页展示；图片保证都在正文里
                md = ensure_images_in_markdown(p.content, p.images)
                data["content_markdown"] = md
                data["content_html"] = markdown_to_html(md)
                data["ocr"] = store.get_ocr(fingerprint)
                data["match"] = None if profile.is_empty else match_post(p, profile)
                return data
        raise HTTPException(404, "帖子不存在")

    @app.post("/api/posts/{fingerprint}/ocr")
    def post_ocr(fingerprint: str) -> dict[str, Any]:
        """对单篇帖子的图片做离线看图摘录（同步执行，单张约 5–10 秒）。"""
        posts = {p.fingerprint: p for p in store.load_posts()}
        post = posts.get(fingerprint)
        if not post:
            raise HTTPException(404, "帖子不存在")
        if not post.images:
            raise HTTPException(400, "这篇帖子没有图片")
        result = run_ocr(store, fingerprint=fingerprint, max_images=4)
        if result.get("error") == "ocr_unavailable":
            raise HTTPException(503, result.get("message") or "离线 OCR 不可用")
        return {"result": result, "ocr": store.get_ocr(fingerprint)}

    @app.get("/api/snippets")
    def snippets() -> list[dict[str, Any]]:
        return [s.to_dict() for s in store.load_snippets()]

    @app.get("/api/favorites")
    def get_favorites() -> dict[str, Any]:
        return {"fingerprints": store.favorites()}

    @app.post("/api/favorites/{fingerprint}")
    def add_favorite(fingerprint: str) -> dict[str, Any]:
        if not any(p.fingerprint == fingerprint for p in store.load_posts()):
            raise HTTPException(404, "帖子不存在")
        return {"fingerprint": fingerprint, "favorited": True, "added": store.favorite(fingerprint)}

    @app.delete("/api/favorites/{fingerprint}")
    def remove_favorite(fingerprint: str) -> dict[str, Any]:
        return {"fingerprint": fingerprint, "favorited": False, "removed": store.unfavorite(fingerprint)}

    @app.post("/api/import")
    def import_files(req: ImportRequest) -> dict[str, Any]:
        paths = [Path(p).resolve() for p in req.paths]
        missing = [str(p) for p in paths if not p.exists()]
        if missing:
            raise HTTPException(400, "路径不存在：" + ", ".join(missing))
        result = run_import(store, paths, source="web_import")
        run_export(store, export_dir)
        return result

    @app.post("/api/nowcoder")
    def nowcoder_collect(req: NowcoderRequest) -> dict[str, Any]:
        try:
            result = run_nowcoder(
                store,
                queries=[req.query.strip()],
                pages=req.pages,
                max_details=req.max_details,
                delay=req.delay,
                max_requests=req.max_requests,
                tag_id=None if req.no_tag else 818,
                raw_dir=raw_dir,
            )
        except Exception as exc:
            raise HTTPException(502, f"采集失败：{exc}") from exc
        run_export(store, export_dir)
        return result

    @app.post("/api/refresh-images")
    def refresh_images() -> dict[str, Any]:
        """为已标记有图但缺链接的帖子补原图直链（低频，最多 5 篇 / 8 次请求）。"""
        try:
            result = run_refresh_images(store, max_posts=5, delay=2.0, max_requests=8)
        except Exception as exc:
            raise HTTPException(502, f"补图失败：{exc}") from exc
        run_export(store, export_dir)
        return result

    @app.post("/api/export")
    def reexport() -> dict[str, Any]:
        outputs = run_export(store, export_dir)
        return {k: str(v) for k, v in outputs.items()}

    # --- 定时更新（帖子库 / 职位推荐） ---
    @app.get("/api/schedules")
    def get_schedules() -> dict[str, Any]:
        return scheduler.get_all()

    @app.put("/api/schedules/{task}")
    def update_schedule(task: str, req: ScheduleUpdateRequest) -> dict[str, Any]:
        if task not in TASKS:
            raise HTTPException(404, f"未知定时任务：{task}")
        return scheduler.update(task, req.model_dump(exclude_none=True))

    @app.post("/api/schedules/{task}/run")
    def run_schedule_now(task: str) -> dict[str, Any]:
        if task not in TASKS:
            raise HTTPException(404, f"未知定时任务：{task}")
        try:
            return scheduler.run_now(task)
        except RuntimeError as exc:
            raise HTTPException(409, str(exc)) from exc

    # --- 简历与版本管理 ---
    @app.get("/api/resumes")
    def list_resumes() -> list[dict[str, Any]]:
        return resumes.list_resumes()

    @app.post("/api/resumes", status_code=201)
    def create_resume(req: ResumeCreate) -> dict[str, Any]:
        return resumes.create_resume(req.title, req.content, req.target_role, req.note)

    def _parse_pdf_upload(data: bytes, filename: str) -> dict[str, Any]:
        """解析上传的 PDF 字节：缺依赖 503、文件/内容问题 400。"""
        try:
            return extract_pdf(data, filename)
        except PdfUnavailable as exc:
            raise HTTPException(503, str(exc)) from exc
        except PdfError as exc:
            raise HTTPException(400, str(exc)) from exc

    def _pdf_payload(data: bytes, meta: dict[str, Any]) -> dict[str, Any]:
        return {
            "data": data, "filename": meta["filename"], "sha256": meta["sha256"],
            "pages": meta["pages"], "size": meta["size"], "ocr_used": meta["ocr_used"],
        }

    def _extracted_summary(meta: dict[str, Any]) -> dict[str, Any]:
        return {k: meta[k] for k in ("filename", "pages", "chars", "ocr_used", "ocr_pages", "size", "elapsed")}

    # 上传 PDF（原始请求体 application/pdf，不依赖 python-multipart）
    @app.post("/api/resumes/upload", status_code=201)
    async def upload_resume_pdf(request: Request, title: str = "", target_role: str = "",
                                note: str = "", filename: str = "") -> dict[str, Any]:
        data = await request.body()
        meta = _parse_pdf_upload(data, filename)
        stem = meta["filename"][:-4].strip() or "我的简历"
        resume = resumes.create_resume(
            title.strip() or stem, meta["text"], target_role.strip(),
            note.strip() or f"上传 PDF：{meta['filename']}",
            pdf=_pdf_payload(data, meta),
        )
        return {"resume": resume, "extracted": _extracted_summary(meta)}

    @app.post("/api/resumes/{resume_id}/versions/pdf", status_code=201)
    async def upload_resume_version_pdf(resume_id: str, request: Request, note: str = "",
                                        filename: str = "") -> dict[str, Any]:
        if not resumes.get_resume(resume_id, include_versions=False):
            raise HTTPException(404, "简历不存在")
        data = await request.body()
        meta = _parse_pdf_upload(data, filename)
        dup = resumes.version_with_sha(resume_id, meta["sha256"])
        if dup:
            raise HTTPException(409, f"这份 PDF 已作为该简历的 v{dup} 上传过，未重复保存")
        resume = resumes.save_version(
            resume_id, meta["text"],
            note.strip() or f"上传 PDF：{meta['filename']}",
            pdf=_pdf_payload(data, meta),
        )
        if not resume:
            raise HTTPException(404, "简历不存在")
        return {"resume": resume, "extracted": _extracted_summary(meta)}

    @app.get("/api/resumes/{resume_id}/versions/{version}/file")
    def get_resume_version_file(resume_id: str, version: int, download: int = 0):
        got = resumes.get_version_file(resume_id, version)
        if not got:
            raise HTTPException(404, "该版本没有可用的 PDF 原件")
        return FileResponse(
            got["path"], media_type="application/pdf", filename=got["file_name"],
            content_disposition_type="attachment" if download else "inline",
        )

    @app.post("/api/resumes/{resume_id}/versions/{version}/export-pdf")
    def export_resume_version_pdf(
        resume_id: str,
        version: int,
        req: ResumeVersionExportPdfRequest | None = None,
    ) -> dict[str, Any]:
        req = req or ResumeVersionExportPdfRequest()
        r = resumes.get_resume(resume_id)
        if not r:
            raise HTTPException(404, "简历不存在")
        ver = next((v for v in r["versions"] if v["version"] == version), None)
        if not ver:
            raise HTTPException(404, f"版本 v{version} 不存在")
        prof = load_autofill_profile(autofill_profile_path)
        try:
            rendered = render_resume_pdf(
                ver["content"],
                title=r["title"],
                target_role=r.get("target_role", ""),
                profile=prof,
                include_photo=req.include_photo,
            )
        except PdfExportError as exc:
            raise HTTPException(500, str(exc)) from exc
        safe_title = "".join(c for c in (r["title"] or "resume") if c not in '\\/:*?"<>|').strip() or "resume"
        file_name = f"{safe_title}_v{version}.pdf"
        if req.attach:
            resumes.attach_file(resume_id, version, {
                "data": rendered["pdf_bytes"],
                "filename": file_name,
                "size": rendered["size"],
                "pages": rendered["pages"],
                "ocr_used": False,
            })
        view_url = f"/api/resumes/{resume_id}/versions/{version}/file"
        return {
            "resume_id": resume_id,
            "version": version,
            "file_name": file_name,
            "size": rendered["size"],
            "pages": rendered["pages"],
            "engine": rendered["engine"],
            "attached": req.attach,
            "view_url": view_url,
            "download_url": f"{view_url}?download=1",
        }

    @app.post("/api/resumes/export-pdf")
    def export_draft_pdf(req: ResumeExportPdfRequest) -> Response:
        prof = load_autofill_profile(autofill_profile_path)
        try:
            rendered = render_resume_pdf(
                req.content,
                title=req.title,
                target_role=req.target_role,
                profile=prof,
                include_photo=req.include_photo,
            )
        except PdfExportError as exc:
            raise HTTPException(500, str(exc)) from exc
        return Response(
            content=rendered["pdf_bytes"],
            media_type="application/pdf",
            headers={
                "Content-Disposition": 'attachment; filename="resume.pdf"',
                "X-PDF-Engine": rendered["engine"],
                "X-PDF-Pages": str(rendered["pages"]),
            },
        )

    # --- 按风格生成简历（只读生成，不写库；保存版本走已有接口） ---
    @app.get("/api/resume-styles")
    def resume_styles() -> dict[str, Any]:
        return list_styles(store)

    @app.post("/api/resumes/generate")
    def generate_resume(req: GenerateRequest) -> dict[str, Any]:
        content = req.content or ""
        role = req.target_role
        if req.resume_id:
            resume = resumes.get_resume(req.resume_id)
            if not resume:
                raise HTTPException(404, "简历不存在")
            ver_no = req.version or resume["current_version"]
            ver = resumes.get_version(req.resume_id, ver_no)
            if not ver:
                raise HTTPException(404, "版本不存在")
            content = content or ver["content"]
            role = role or resume.get("target_role", "")
        if not content.strip():
            raise HTTPException(400, "请提供简历内容或选择简历版本")
        try:
            return build_resume(content, req.style_id, role, store)
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc

    @app.get("/api/resumes/{resume_id}")
    def get_resume(resume_id: str) -> dict[str, Any]:
        data = resumes.get_resume(resume_id)
        if not data:
            raise HTTPException(404, "简历不存在")
        return data

    @app.post("/api/resumes/{resume_id}/versions")
    def save_version(resume_id: str, req: ResumeVersionSave) -> dict[str, Any]:
        data = resumes.save_version(
            resume_id, req.content, req.note, req.title, req.target_role
        )
        if not data:
            raise HTTPException(404, "简历不存在")
        return data

    @app.post("/api/resumes/{resume_id}/rollback")
    def rollback(resume_id: str, req: RollbackRequest) -> dict[str, Any]:
        data = resumes.rollback(resume_id, req.version, req.note)
        if not data:
            raise HTTPException(404, "简历或版本不存在")
        return data

    @app.get("/api/resumes/{resume_id}/compare")
    def compare(resume_id: str, v1: int = Query(..., ge=1), v2: int = Query(..., ge=1)) -> dict[str, Any]:
        data = resumes.compare(resume_id, v1, v2)
        if not data:
            raise HTTPException(404, "版本不存在")
        return data

    @app.delete("/api/resumes/{resume_id}")
    def delete_resume(resume_id: str) -> dict[str, bool]:
        return {"deleted": resumes.delete_resume(resume_id)}

    # --- 投递追踪：投递记录 / 阶段推进 / 漏斗统计 / 截屏识别草稿 ---
    @app.get("/api/applications")
    def list_applications(status: str = "", q: str = "") -> dict[str, Any]:
        items = apps.list(status=status, q=q)
        return {"total": len(items), "items": items, "drafts": apps.drafts()}

    @app.get("/api/applications/drafts")
    def list_application_drafts() -> dict[str, Any]:
        drafts = apps.drafts()
        return {"total": len(drafts), "items": drafts}

    @app.get("/api/applications/stats")
    def application_stats() -> dict[str, Any]:
        return apps.stats()

    @app.get("/api/applications/options")
    def application_options() -> dict[str, Any]:
        resume_list = []
        for r in resumes.list_resumes():
            detail = resumes.get_resume(r["id"]) or r
            resume_list.append({
                "id": r["id"],
                "title": r.get("title") or "",
                "target_role": r.get("target_role") or "",
                "current_version": int(r.get("current_version") or 1),
                "versions": [
                    {"version": v["version"], "note": v.get("note", ""), "created_at": v.get("created_at", "")}
                    for v in detail.get("versions", [])
                ],
            })
        recs = apps.list(include_drafts=True)
        companies = sorted({r["company"] for r in recs if r.get("company")})
        used_channels = [r["channel"] for r in recs if r.get("channel")]
        channels = list(dict.fromkeys(used_channels + CHANNELS))
        return {
            "resumes": resume_list,
            "companies": companies,
            "channels": channels,
            "stages": [{"key": k, "label": v} for k, v in STAGES],
            "outcomes": [{"key": k, "label": v} for k, v in OUTCOME_LABELS.items()],
        }

    @app.get("/api/applications/export.csv")
    def export_applications_csv() -> Response:
        content = apps.export_csv().encode("utf-8")
        return Response(
            content=content,
            media_type="text/csv; charset=utf-8",
            headers={"Content-Disposition": 'attachment; filename="applications.csv"'},
        )

    @app.post("/api/applications/import")
    def import_applications(req: ApplicationsImport) -> dict[str, Any]:
        if not req.csv_text.strip():
            raise HTTPException(400, "CSV 内容为空")
        return apps.import_csv(req.csv_text)

    @app.post("/api/applications/capture")
    def capture_application(req: CaptureRequest) -> dict[str, Any]:
        """截屏识别生成待确认草稿：传 text 则跳过截屏直接用文本（快捷键进程已截屏）。"""
        known = [r["company"] for r in apps.list(include_drafts=True) if r.get("company")]
        try:
            data = capture_and_extract(text=req.text or None, known_companies=known)
        except OcrUnavailable as exc:
            raise HTTPException(503, str(exc)) from exc
        except RuntimeError as exc:
            raise HTTPException(500, str(exc)) from exc
        signal = data.get("signal") or {}
        sig_label = signal.get("label", "")
        if sig_label and signal.get("when"):
            sig_label = f"{sig_label}（{signal['when']}）"
        draft = apps.create(
            {
                "company": data.get("company", ""),
                "position": data.get("position", ""),
                "channel": data.get("channel", ""),
                "applied_at": data.get("applied_at", ""),
                "kind": "update" if signal.get("action") else "new",
                "signal_action": signal.get("action", ""),
                "signal_stage": signal.get("stage", ""),
                "signal_label": sig_label,
            },
            source="screen_ocr",
            needs_review=True,
            ocr_text=(data.get("text") or "")[:8000],
        )
        duplicate = None if signal.get("action") else apps.find_similar(
            draft.get("company", ""), draft.get("position", "")
        )
        return {
            "draft": draft,
            "duplicate": duplicate,
            "signal": signal,
            "extracted": {k: data.get(k) for k in ("company", "position", "channel", "applied_at", "lines", "elapsed", "capture")},
            "text_preview": (data.get("text") or "")[:600],
        }

    @app.post("/api/applications", status_code=201)
    def create_application(req: ApplicationCreate) -> dict[str, Any]:
        try:
            return apps.create(req.model_dump(), source="manual")
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc

    @app.get("/api/applications/{app_id}")
    def get_application(app_id: str) -> dict[str, Any]:
        rec = apps.get(app_id)
        if not rec:
            raise HTTPException(404, "投递记录不存在")
        return rec

    @app.get("/api/applications/{app_id}/related-posts")
    def get_application_related_posts(app_id: str) -> dict[str, Any]:
        rec = apps.get(app_id)
        if not rec:
            raise HTTPException(404, "投递记录不存在")
        company = (rec.get("company") or "").strip()
        if not company:
            return {"company": "", "total": 0, "items": []}
        kw = company.lower()
        short_kw = re.sub(r"(科技|信息|网络|软件|电子|股份|有限|集团|公司)+$", "", kw).strip() or kw
        matched = []
        for p in _visible_posts():
            hay = f"{p.company} {p.title} {p.body[:300]}".lower()
            if (len(short_kw) >= 2 and short_kw in hay) or kw in hay:
                matched.append({
                    "post_id": p.post_id,
                    "title": p.title,
                    "company": p.company,
                    "content_type": p.content_type,
                    "tech_stack": list(p.tech_stack or [])[:6],
                    "url": p.source_url,
                    "created_at": p.created_at,
                    "excerpt": (p.body or "").replace("\n", " ").strip()[:140],
                })
        return {"company": company, "total": len(matched), "items": matched[:12]}

    @app.patch("/api/applications/{app_id}")
    def update_application(app_id: str, req: ApplicationUpdate) -> dict[str, Any]:
        patch = {k: v for k, v in req.model_dump().items() if v is not None}
        if "needs_review" in patch:
            patch["needs_review"] = 1 if patch["needs_review"] else 0
        data = apps.update(app_id, patch)
        if not data:
            raise HTTPException(404, "投递记录不存在")
        return data

    @app.post("/api/applications/{app_id}/advance")
    def advance_application(app_id: str, req: ApplicationAdvance) -> dict[str, Any]:
        try:
            return apps.advance(app_id, req.stage or None, req.date or "", req.note or "")
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc

    @app.post("/api/applications/{app_id}/fail")
    def fail_application(app_id: str, req: ApplicationFail) -> dict[str, Any]:
        try:
            return apps.mark_failed(app_id, req.date or "", req.note or "")
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc

    @app.post("/api/applications/{app_id}/confirm")
    def confirm_application(app_id: str) -> dict[str, Any]:
        data = apps.confirm(app_id)
        if not data:
            raise HTTPException(404, "投递记录不存在")
        return data

    @app.delete("/api/applications/{app_id}")
    def delete_application(app_id: str) -> dict[str, bool]:
        return {"deleted": apps.delete(app_id)}

    # --- 规则引擎 + 范例检索诊断 ---
    @app.post("/api/diagnose")
    def diagnose_resume(req: DiagnoseRequest) -> dict[str, Any]:
        content = req.content
        target_role = req.target_role
        if req.resume_id:
            resume = resumes.get_resume(req.resume_id)
            if not resume:
                raise HTTPException(404, "简历不存在")
            ver_no = req.version or resume["current_version"]
            ver = resumes.get_version(req.resume_id, ver_no)
            if not ver:
                raise HTTPException(404, "版本不存在")
            content = content or ver["content"]
            target_role = target_role or resume["target_role"]
        if not content:
            raise HTTPException(400, "请提供简历内容或选择简历版本")
        if req.save_version and req.resume_id:
            resumes.save_version(req.resume_id, content, note="诊断快照")
        return diagnose(content, target_role, store)

    # --- 对话 Agent（复用 MCP 工具层，写操作 HITL） ---
    def _agent() -> ChatAgent:
        return ChatAgent(mcp, chat_store, load_config(llm_config_path))

    def _chat_payload(result: dict[str, Any]) -> dict[str, Any]:
        reply = result.get("reply") or ""
        result["content_html"] = markdown_to_html(reply) if reply else ""
        return result

    @app.get("/api/chat/config")
    def get_chat_config() -> dict[str, Any]:
        return load_config(llm_config_path).public_dict()

    @app.put("/api/chat/config")
    def put_chat_config(req: ChatConfigRequest) -> dict[str, Any]:
        if req.clear_api_key:
            cfg = clear_api_key(llm_config_path)
        else:
            cfg = save_config(req.model_dump(exclude={"clear_api_key"}), llm_config_path)
        return cfg.public_dict()

    @app.get("/api/chat/tools")
    def chat_tools() -> dict[str, Any]:
        return {
            "tools": [
                {"name": t["name"], "description": t["description"], "write": t["name"] in WRITE_TOOLS}
                for t in mcp.tools()
            ]
        }

    @app.get("/api/chat/sessions")
    def chat_sessions() -> dict[str, Any]:
        return {"items": chat_store.list_sessions()}

    @app.post("/api/chat/sessions", status_code=201)
    def create_chat_session() -> dict[str, Any]:
        return chat_store.create_session()

    @app.get("/api/chat/sessions/{session_id}")
    def get_chat_session(session_id: str) -> dict[str, Any]:
        session = chat_store.get_session(session_id)
        if not session:
            raise HTTPException(404, "会话不存在")
        items = chat_store.messages(session_id)
        for msg in items:
            if msg["role"] == "assistant" and msg.get("content"):
                msg["content_html"] = markdown_to_html(msg["content"])
        attach_cards_to_messages(items)
        return {"session": session, "messages": items}

    @app.delete("/api/chat/sessions/{session_id}")
    def delete_chat_session(session_id: str) -> dict[str, bool]:
        return {"deleted": chat_store.delete_session(session_id)}

    @app.patch("/api/chat/sessions/{session_id}")
    def rename_chat_session(session_id: str, payload: dict[str, Any]) -> dict[str, Any]:
        try:
            updated = chat_store.rename_session(session_id, str(payload.get("title") or ""))
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc
        if not updated:
            raise HTTPException(404, "会话不存在")
        return updated

    def _sse_stream(run: Callable[[Any], dict[str, Any]]) -> StreamingResponse:
        """在后台线程跑 Agent，把一个一个事件实时转成 SSE 推给前端。"""
        q: queue.Queue[tuple[str, dict[str, Any]]] = queue.Queue()

        def worker() -> None:
            try:
                result = _chat_payload(run(lambda kind, payload: q.put((kind, payload))))
                q.put(("done", {"result": {
                    "reply": result.get("reply") or "",
                    "content_html": result.get("content_html") or "",
                    "pending": result.get("pending"),
                    "error": result.get("error"),
                }}))
            except Exception as exc:  # noqa: BLE001
                q.put(("error", {"message": str(exc)}))
                q.put(("done", {"result": {"reply": "", "content_html": "",
                                           "pending": None, "error": str(exc)}}))

        threading.Thread(target=worker, daemon=True).start()

        def gen():
            while True:
                kind, payload = q.get()
                yield f"event: {kind}\ndata: {json.dumps(payload, ensure_ascii=False)}\n\n"
                if kind == "done":
                    break

        return StreamingResponse(
            gen(), media_type="text/event-stream",
            headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
        )

    @app.post("/api/chat/sessions/{session_id}/stream")
    def send_chat_stream(session_id: str, req: ChatMessageRequest) -> StreamingResponse:
        if not chat_store.get_session(session_id):
            raise HTTPException(404, "会话不存在")
        if not req.message.strip():
            raise HTTPException(400, "消息不能为空")
        agent = _agent()
        return _sse_stream(lambda cb: agent.send(session_id, req.message, on_event=cb))

    @app.post("/api/chat/sessions/{session_id}/confirm/stream")
    def confirm_chat_stream(session_id: str, req: ChatConfirmRequest) -> StreamingResponse:
        if not chat_store.get_session(session_id):
            raise HTTPException(404, "会话不存在")
        if not chat_store.pending_message(session_id):
            raise HTTPException(400, "当前没有待确认的操作")
        agent = _agent()
        return _sse_stream(lambda cb: agent.confirm(session_id, req.approved, on_event=cb))

    @app.post("/api/chat/sessions/{session_id}/send")
    def send_chat_message(session_id: str, req: ChatMessageRequest) -> dict[str, Any]:
        try:
            return _chat_payload(_agent().send(session_id, req.message))
        except KeyError as exc:
            raise HTTPException(404, str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc

    @app.post("/api/chat/sessions/{session_id}/confirm")
    def confirm_chat_action(session_id: str, req: ChatConfirmRequest) -> dict[str, Any]:
        try:
            return _chat_payload(_agent().confirm(session_id, req.approved))
        except KeyError as exc:
            raise HTTPException(404, str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc

    # --- 职位推荐（可配置信息源、已投递去重、公司屏蔽、半自动投递辅助） ---
    @app.get("/api/jobs/sources")
    def list_job_sources() -> dict[str, Any]:
        return {"items": jobs.list_sources()}

    @app.post("/api/jobs/sources", status_code=201)
    def add_job_source(req: JobSourceRequest) -> dict[str, Any]:
        try:
            return jobs.add_source(req.model_dump(exclude_unset=True))
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc

    @app.put("/api/jobs/sources/{source_id}")
    def update_job_source(source_id: str, req: JobSourceRequest) -> dict[str, Any]:
        out = jobs.update_source(source_id, req.model_dump(exclude_unset=True))
        if not out:
            raise HTTPException(404, "信息源不存在")
        return out

    @app.delete("/api/jobs/sources/{source_id}")
    def delete_job_source(source_id: str) -> dict[str, bool]:
        return {"deleted": jobs.delete_source(source_id)}

    @app.post("/api/jobs/sources/{source_id}/fetch")
    def fetch_job_source(source_id: str) -> dict[str, Any]:
        try:
            return jobs.fetch_source(source_id)
        except KeyError as exc:
            raise HTTPException(404, str(exc)) from exc

    @app.post("/api/jobs/fetch-all")
    def fetch_all_job_sources() -> dict[str, Any]:
        return {"items": jobs.fetch_all()}

    @app.post("/api/jobs/sync")
    def sync_docs_jobs(req: JobDocsSyncRequest) -> dict[str, Any]:
        from . import docs_sync
        try:
            rows = docs_sync.sync_docs(req.url)
        except docs_sync.BrowserSyncUnavailable as exc:
            raise HTTPException(503, str(exc)) from exc
        except docs_sync.DocsSyncError as exc:
            raise HTTPException(400, str(exc)) from exc
        src = next((s for s in jobs.list_sources() if s["url"] == req.url), None)
        if not src:
            src = jobs.add_source({"name": req.name, "url": req.url, "kind": "docs_qq"})
        elif src["kind"] != "docs_qq":
            jobs.update_source(src["id"], {"kind": "docs_qq"})
            src = jobs.get_source(src["id"])
        stats = jobs.ingest_rows(rows, source_id=src["id"], source_name=src["name"])
        jobs._set_source_status(src["id"], _now(), "ok", "")
        return {"source": src["name"], "status": "ok", "total": len(rows), **stats}

    @app.get("/api/jobs/recommendations")
    def job_recommendations(
        q: str = "",
        location: str = "",
        industry: str = "",
        job_type: str = "",
        source_id: str = "",
        has_referral: bool = False,
        has_url: bool = False,
        sort: str = "latest",
        limit: int = Query(100, ge=1, le=500),
        offset: int = Query(0, ge=0),
    ) -> dict[str, Any]:
        af = load_autofill_profile(app.state.autofill_profile_path)
        up = _current_profile()
        target_cities = [c for c in re.split(r"[/、,，\s]+", f"{af.get('target_city', '')} {af.get('current_city', '')}") if c.strip()]
        target_roles = list(up.target_roles) + [r for r in re.split(r"[/、,，\s]+", str(af.get("target_position") or "")) if r.strip()]
        return jobs.recommendations(
            q=q,
            limit=limit,
            offset=offset,
            location=location,
            industry=industry,
            job_type=job_type,
            source_id=source_id,
            has_referral=has_referral,
            has_url=has_url,
            sort=sort,
            target_cities=target_cities,
            target_roles=target_roles,
            target_companies=list(up.companies),
        )

    _LOCAL_ASSET_SLOTS = ("id_card_front", "id_card_back", "photo", "transcript", "enrollment_report")
    _LOCAL_ASSET_EXTS = ("jpg", "jpeg", "png", "webp", "pdf")
    _LOCAL_ASSET_MIMES = {
        ".jpg": "image/jpeg",
        ".jpeg": "image/jpeg",
        ".png": "image/png",
        ".webp": "image/webp",
        ".pdf": "application/pdf",
    }

    def _local_assets_dir() -> Path:
        return Path(app.state.autofill_profile_path).parent / "autofill_assets"

    def _find_local_asset(slot: str) -> Path | None:
        base = _local_assets_dir()
        if not base.is_dir():
            return None
        for ext in _LOCAL_ASSET_EXTS:
            p = base / f"{slot}.{ext}"
            if p.is_file():
                return p
        return None

    def _get_local_assets_info() -> dict[str, dict[str, Any]]:
        out: dict[str, dict[str, Any]] = {}
        for slot in _LOCAL_ASSET_SLOTS:
            p = _find_local_asset(slot)
            out[slot] = {"exists": bool(p), "file_name": p.name if p else ""}
        return out

    def _get_local_assets_payload() -> dict[str, dict[str, str]]:
        out: dict[str, dict[str, str]] = {}
        for slot in _LOCAL_ASSET_SLOTS:
            p = _find_local_asset(slot)
            if p and p.is_file():
                mime = _LOCAL_ASSET_MIMES.get(p.suffix.lower(), "application/octet-stream")
                b64 = base64.b64encode(p.read_bytes()).decode("ascii")
                out[slot] = {"fileName": p.name, "fileData": f"data:{mime};base64,{b64}"}
        return out

    # --- 一键填表：个人投递资料 ---
    @app.get("/api/jobs/autofill-profile")
    def get_autofill_profile() -> dict[str, Any]:
        profile = load_autofill_profile(app.state.autofill_profile_path)
        assets = _get_local_assets_info()
        return {
            "profile": profile,
            "fields": PROFILE_FIELDS,
            "ready": profile_ready(profile),
            "local_assets": assets,
            "id_card_assets": {"front": assets["id_card_front"], "back": assets["id_card_back"]},
        }

    @app.post("/api/jobs/autofill-profile/asset/{slot}")
    async def upload_autofill_asset(slot: str, payload: dict[str, Any]) -> dict[str, Any]:
        if slot not in _LOCAL_ASSET_SLOTS:
            raise HTTPException(400, f"不支持的附件槽位：{slot}")
        data_url = str(payload.get("data_url") or "").strip()
        file_name = str(payload.get("file_name") or f"{slot}.jpg").strip()
        if not data_url:
            raise HTTPException(400, "缺少文件内容")
        b64_part = data_url.split(",", 1)[1] if "," in data_url else data_url
        try:
            raw = base64.b64decode(b64_part)
        except Exception as exc:
            raise HTTPException(400, "文件 base64 解码失败") from exc
        if not raw or len(raw) > 15 * 1024 * 1024:
            raise HTTPException(400, "文件为空或超过 15MB 限制")
        suffix = Path(file_name).suffix.lower().lstrip(".")
        if suffix not in _LOCAL_ASSET_EXTS:
            suffix = "pdf" if "pdf" in data_url[:40].lower() else "jpg"
        base = _local_assets_dir()
        base.mkdir(parents=True, exist_ok=True)
        for old_ext in _LOCAL_ASSET_EXTS:
            old = base / f"{slot}.{old_ext}"
            if old.is_file():
                old.unlink(missing_ok=True)
        target = base / f"{slot}.{suffix}"
        target.write_bytes(raw)
        return {"ok": True, "local_assets": _get_local_assets_info()}

    @app.delete("/api/jobs/autofill-profile/asset/{slot}")
    def delete_autofill_asset(slot: str) -> dict[str, Any]:
        if slot not in _LOCAL_ASSET_SLOTS:
            raise HTTPException(400, f"不支持的附件槽位：{slot}")
        p = _find_local_asset(slot)
        if p and p.is_file():
            p.unlink(missing_ok=True)
        return {"ok": True, "local_assets": _get_local_assets_info()}

    @app.put("/api/jobs/autofill-profile")
    def put_autofill_profile(req: AutofillProfileRequest) -> dict[str, Any]:
        data = req.model_dump()
        if data.get("resume_id") and not resumes.get_resume(data["resume_id"], include_versions=False):
            raise HTTPException(400, "所选简历不存在")
        profile = save_autofill_profile(data, app.state.autofill_profile_path)
        return {"profile": profile, "fields": PROFILE_FIELDS, "ready": profile_ready(profile)}

    @app.post("/api/jobs/autofill-profile/import-resume")
    def import_resume_to_autofill_profile(payload: dict[str, Any] | None = None) -> dict[str, Any]:
        """从指定简历（或当前最新简历）解析教育/实习/项目/技能结构化数组，供前端一键导入填表资料。"""
        rid = str((payload or {}).get("resume_id") or "").strip()
        prof = load_autofill_profile(app.state.autofill_profile_path)
        if rid:
            r = resumes.get_resume(rid)
            if not r:
                raise HTTPException(404, "所选简历不存在")
            cur_v = int(r["current_version"])
            ver = next((v for v in (r.get("versions") or []) if int(v["version"]) == cur_v), None)
            content = (ver.get("content") or "") if ver else ""
            r_title = r.get("title") or ""
        else:
            content, r_title, _ = _active_resume_content(prof)
        if not content.strip():
            raise HTTPException(400, "当前没有可解析的简历正文，请先在「简历版本」创建或上传简历")
        # 传入空的 structured 列表以强制从 resume_content 解析
        blank = {**prof, "education": [], "experience": [], "projects": [], "skills": []}
        parsed = build_jah_sync_payload(blank, resume_content=content)
        return {
            "resume_title": r_title,
            "education": parsed["education"],
            "experience": parsed["experience"],
            "projects": parsed["projects"],
            "skills": parsed["skills"],
        }

    def _resume_file_for_autofill(profile: dict[str, Any]) -> tuple[str, str]:
        """为填表选择简历 PDF：优先所选简历，未选则取最新一份；当前版本无原件时回退最近带 PDF 的版本。"""
        rid = (profile or {}).get("resume_id") or ""
        if not rid:
            all_resumes = resumes.list_resumes()
            rid = all_resumes[0]["id"] if all_resumes else ""
        if not rid:
            return "", ""
        res = resumes.get_resume(rid)
        if not res:
            return "", ""
        versions = sorted(res.get("versions") or [], key=lambda v: int(v.get("version") or 0), reverse=True)
        for v in versions:
            if not v.get("has_file"):
                continue
            info = resumes.get_version_file(rid, int(v["version"]))
            if info:
                return str(info["path"]), str(info.get("file_name") or "")
        return "", ""

    def _autofill_context(job_id: str) -> dict[str, Any]:
        """组装填表资料（个人资料 + 职位 + 简历附件）；HTTP 接口与页面内浮窗共用。"""
        job = jobs.get_job(job_id) if job_id else None
        profile = load_autofill_profile(app.state.autofill_profile_path)
        if not profile_ready(profile):
            raise ValueError("请先在 Career Hub 的「填表资料」里填写并保存姓名、手机号或邮箱")
        resume_path, _ = _resume_file_for_autofill(profile)
        return {"profile": profile, "job": job or {}, "resume_file": resume_path}

    # 页面内浮窗按钮（Alt+Q）点击时，由内置浏览器线程回调这里取填表资料
    apply_browser.set_autofill_context(_autofill_context)

    @app.post("/api/jobs/{job_id}/autofill")
    def autofill_job(job_id: str) -> dict[str, Any]:
        job = jobs.get_job(job_id)
        if not job:
            raise HTTPException(404, "职位不存在")
        try:
            ctx = _autofill_context(job_id)
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc
        url = (job.get("url") or "").strip()
        try:
            report = app.state.apply_browser.autofill(
                job_id, url=url, profile=ctx["profile"], job=ctx["job"], resume_file=ctx["resume_file"],
            )
        except BrowserUnavailable as exc:
            raise HTTPException(503, str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc
        except Exception as exc:  # noqa: BLE001
            raise HTTPException(502, f"自动填表失败：{exc}") from exc
        return {**report, "job_id": job_id, "company": job["company"], "position": job["position"]}

    @app.get("/api/jobs/blocked")
    def list_blocked_companies() -> dict[str, Any]:
        return {"items": jobs.list_blocked()}

    @app.post("/api/jobs/block")
    def block_company(req: JobBlockRequest) -> dict[str, Any]:
        return jobs.block_company(req.company, req.reason or "不感兴趣")

    @app.delete("/api/jobs/block/{company_norm}")
    def unblock_company(company_norm: str) -> dict[str, bool]:
        return {"deleted": jobs.unblock_company(company_norm)}

    @app.get("/api/jobs/{job_id}/apply-assist")
    def job_apply_assist(job_id: str, resume_id: str = "", resume_version: int | None = None) -> dict[str, Any]:
        try:
            out = jobs.apply_assist(job_id, resume_id=resume_id, resume_version=resume_version)
        except KeyError as exc:
            raise HTTPException(404, str(exc)) from exc
        profile = load_autofill_profile(app.state.autofill_profile_path)
        out["autofill_ready"] = profile_ready(profile)
        return out

    @app.get("/api/jobs/browser/status")
    def job_browser_status() -> dict[str, Any]:
        return app.state.apply_browser.status()

    @app.post("/api/jobs/browser/close")
    def close_job_browser() -> dict[str, Any]:
        return app.state.apply_browser.close()

    @app.post("/api/jobs/{job_id}/open-browser")
    def open_job_in_browser(job_id: str) -> dict[str, Any]:
        job = jobs.get_job(job_id)
        if not job:
            raise HTTPException(404, "职位不存在")
        url = (job.get("url") or "").strip()
        if not url:
            raise HTTPException(400, "该职位没有招聘链接")
        try:
            info = app.state.apply_browser.open(url, job_id=job_id)
        except BrowserUnavailable as exc:
            raise HTTPException(503, str(exc)) from exc
        except Exception as exc:
            raise HTTPException(502, f"打开招聘页失败：{exc}") from exc
        return {"job_id": job_id, "company": job["company"], "position": job["position"], **info}

    @app.post("/api/jobs/{job_id}/register")
    def register_job_application(job_id: str, req: JobRegisterRequest | None = None) -> dict[str, Any]:
        try:
            payload = req.model_dump(exclude_none=True) if req else {}
            return {"application": jobs.register_application(job_id, payload)}
        except KeyError as exc:
            raise HTTPException(404, str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc

    # --- 浏览器扩展（Manifest V3 本地桥接接口） ---
    @app.get("/api/extension/build-id")
    def extension_build_id() -> dict[str, Any]:
        """返回 extension/dist 最新构建指纹，仅在完整构建标记 .build_id 与核心产物全部落盘后返回，防止构建中途重载报错。"""
        dist_dir = ROOT / "extension" / "dist"
        marker = dist_dir / ".build_id"
        if not marker.exists():
            return {"ok": False, "build_id": ""}
        for rel in ("content.js", "background.js", "manifest.json"):
            if not (dist_dir / rel).exists():
                return {"ok": False, "build_id": ""}
        try:
            build_id = marker.read_text(encoding="utf-8").strip()
        except OSError:
            return {"ok": False, "build_id": ""}
        return {"ok": bool(build_id), "build_id": build_id}

    @app.get("/api/extension/status")
    def extension_status() -> dict[str, Any]:
        prof = load_autofill_profile(app.state.autofill_profile_path)
        llm_cfg = load_config(app.state.llm_config_path)
        resume_path, resume_name = _resume_file_for_autofill(prof)
        return {
            "ok": True,
            "autofill_ready": profile_ready(prof),
            "llm_ready": llm_cfg.is_ready,
            "llm_model": llm_cfg.model if llm_cfg.is_ready else "",
            "resume_name": resume_name,
            "has_resume_pdf": bool(resume_path),
        }

    def _active_resume_content(prof: dict[str, Any]) -> tuple[str, str, int | None]:
        rid = (prof or {}).get("resume_id") or ""
        if not rid:
            all_r = resumes.list_resumes()
            rid = all_r[0]["id"] if all_r else ""
        if not rid:
            return "", "", None
        r = resumes.get_resume(rid)
        if not r:
            return "", "", None
        cur_v = int(r["current_version"])
        ver = next((v for v in (r.get("versions") or []) if int(v["version"]) == cur_v), None)
        return (ver.get("content") or "") if ver else "", r.get("title") or "", cur_v

    @app.get("/api/extension/profile-bundle")
    def extension_profile_bundle() -> dict[str, Any]:
        """供页内悬浮抽屉展示：个人基础资料 + 当前简历各章节（支持一键点填/复制）。"""
        prof = load_autofill_profile(app.state.autofill_profile_path)
        llm_cfg = load_config(app.state.llm_config_path)
        resume_path, resume_name = _resume_file_for_autofill(prof)
        content, r_title, r_ver = _active_resume_content(prof)
        basic_items: list[dict[str, str]] = []
        for f in PROFILE_FIELDS:
            val = str(prof.get(f["key"]) or "").strip()
            if val:
                basic_items.append({"key": f["key"], "label": f["label"], "value": val, "group": f["group"]})
        for ck, cv in (prof.get("custom_fields") or {}).items():
            if str(cv or "").strip():
                basic_items.append({"key": f"custom:{ck}", "label": str(ck), "value": str(cv), "group": "自定义"})
        return {
            "ok": True,
            "autofill_ready": profile_ready(prof),
            "llm_ready": llm_cfg.is_ready,
            "llm_model": llm_cfg.model if llm_cfg.is_ready else "",
            "resume_title": r_title,
            "resume_version": r_ver,
            "resume_name": resume_name,
            "has_resume_pdf": bool(resume_path),
            "basic_items": basic_items,
            "resume_sections": extract_resume_sections(content),
        }

    @app.get("/api/extension/resume-pdf")
    def extension_resume_pdf() -> dict[str, Any]:
        """返回当前默认简历 PDF 的 base64，供浏览器扩展通过 DataTransfer 注入 input[type=file]。"""
        prof = load_autofill_profile(app.state.autofill_profile_path)
        resume_path, resume_name = _resume_file_for_autofill(prof)
        if not resume_path or not Path(resume_path).is_file():
            raise HTTPException(404, "暂无可用简历 PDF，请先在 Career Hub「简历版本」上传或生成 PDF")
        raw = Path(resume_path).read_bytes()
        return {
            "filename": resume_name or Path(resume_path).name,
            "mime": "application/pdf",
            "size": len(raw),
            "base64": base64.b64encode(raw).decode("ascii"),
        }

    @app.get("/api/extension/check-applied")
    def extension_check_applied(url: str = "", title: str = "") -> dict[str, Any]:
        """检查当前招聘页是否已登记投递过（按 URL 或公司名匹配），供扩展侧边栏做重复投递预警。"""
        clean_u = (url or "").split("#")[0].rstrip("/").lower()
        title_s = (title or "").strip().lower()
        stage_labels = dict(STAGES)
        matches: list[dict[str, Any]] = []
        for rec in apps.list(include_drafts=True):
            ru = (rec.get("url") or "").split("#")[0].rstrip("/").lower()
            comp = (rec.get("company") or "").strip()
            comp_low = comp.lower()
            hit_url = bool(clean_u and ru and (ru == clean_u or (len(ru) >= 24 and (clean_u.startswith(ru) or ru.startswith(clean_u)))))
            hit_comp = bool(comp_low and len(comp_low) >= 2 and comp_low in title_s)
            if hit_url or hit_comp:
                matches.append({
                    "id": rec.get("id", ""),
                    "company": comp,
                    "position": rec.get("position", ""),
                    "stage": rec.get("stage", ""),
                    "stage_label": stage_labels.get(rec.get("stage", ""), rec.get("stage", "")),
                    "outcome": rec.get("outcome", ""),
                    "applied_at": rec.get("applied_at", ""),
                })
        return {"ok": True, "applied": len(matches) > 0, "matches": matches[:5]}

    @app.get("/api/extension/jah-sync")
    def extension_jah_sync(resume_id: str = "") -> dict[str, Any]:
        """为 Job-Application-Helper 扩展提供一键同步的完整 UserProfile + 最新 PDF 载荷（支持按 resume_id 切换简历）。"""
        prof = load_autofill_profile(app.state.autofill_profile_path)
        effective_prof = {**prof, "resume_id": resume_id.strip()} if resume_id.strip() else prof
        content, r_title, r_ver = _active_resume_content(effective_prof)
        resume_path, resume_name = _resume_file_for_autofill(effective_prof)
        pdf_b64 = ""
        if resume_path and Path(resume_path).is_file():
            pdf_b64 = base64.b64encode(Path(resume_path).read_bytes()).decode("ascii")
        user_profile = build_jah_sync_payload(
            prof,
            resume_content=content,
            resume_pdf_base64=pdf_b64,
            resume_file_name=resume_name or (Path(resume_path).name if resume_path else ""),
            local_assets=_get_local_assets_payload(),
        )
        all_resumes = []
        active_rid = effective_prof.get("resume_id") or ""
        for r in resumes.list_resumes():
            rp, _ = _resume_file_for_autofill({"resume_id": r["id"]})
            all_resumes.append({
                "id": r["id"],
                "title": r.get("title") or "未命名简历",
                "target_role": r.get("target_role") or "",
                "current_version": int(r.get("current_version") or 1),
                "has_pdf": bool(rp),
            })
        if not active_rid and all_resumes:
            active_rid = all_resumes[0]["id"]
        llm_cfg = load_config(app.state.llm_config_path)
        llm_payload = (
            {
                "provider": llm_cfg.provider,
                "apiKey": llm_cfg.api_key,
                "baseUrl": llm_cfg.base_url,
                "model": llm_cfg.model,
                "temperature": llm_cfg.temperature,
            }
            if llm_cfg.is_ready else None
        )
        return {
            "ok": True,
            "resume_title": r_title,
            "resume_version": r_ver,
            "active_resume_id": active_rid,
            "resumes": all_resumes,
            "has_pdf": bool(pdf_b64),
            "llm_ready": llm_cfg.is_ready,
            "llm": llm_payload,
            "profile": user_profile,
        }

    @app.post("/api/extension/plan-fill")
    def extension_plan_fill(req: ExtensionPlanRequest) -> dict[str, Any]:
        prof = load_autofill_profile(app.state.autofill_profile_path)
        if not profile_ready(prof):
            raise HTTPException(400, "请先在 Career Hub「职位推荐 → 填表资料」里保存姓名、手机号或邮箱")
        matched_job = None
        if req.url:
            clean_u = req.url.split("#")[0].rstrip("/")
            for it in jobs.recommendations(limit=300).get("items", []):
                ju = (it.get("url") or "").split("#")[0].rstrip("/")
                if ju and (ju == clean_u or clean_u.startswith(ju)):
                    matched_job = it
                    break
        resume_text, _, _ = _active_resume_content(prof)
        result = plan_field_values(
            req.controls,
            prof,
            job=matched_job,
            use_llm=req.use_llm,
            resume_text=resume_text,
            section_hint=req.section_hint,
            llm_config_path=app.state.llm_config_path,
        )
        _, resume_name = _resume_file_for_autofill(prof)
        result["resume_name"] = resume_name
        result["matched_job"] = (
            {"id": matched_job["id"], "company": matched_job["company"], "position": matched_job["position"]}
            if matched_job else None
        )
        return result

    @app.post("/api/extension/register", status_code=201)
    def extension_register_application(req: ExtensionRegisterRequest) -> dict[str, Any]:
        company = (req.company or "").strip()
        position = (req.position or "").strip()
        if not company and not position:
            raise HTTPException(400, "请至少填写公司名或岗位名")
        if req.url:
            clean_u = req.url.split("#")[0].rstrip("/")
            for it in jobs.recommendations(limit=300).get("items", []):
                ju = (it.get("url") or "").split("#")[0].rstrip("/")
                if ju and (ju == clean_u or clean_u.startswith(ju)):
                    rec = jobs.register_application(it["id"], {
                        "channel": req.channel or "官网",
                        "applied_at": req.applied_at or None,
                        "note": req.note or "",
                    })
                    return {"application": rec, "linked_job_id": it["id"]}
        all_resumes = resumes.list_resumes()
        rid = all_resumes[0]["id"] if all_resumes else ""
        rver = all_resumes[0]["current_version"] if all_resumes else None
        rec = apps.create(
            {
                "company": company,
                "position": position,
                "channel": req.channel or "官网",
                "applied_at": req.applied_at or datetime.now().strftime("%Y-%m-%d"),
                "url": req.url or "",
                "note": req.note or "通过浏览器扩展登记",
                "resume_id": rid,
                "resume_version": rver,
            },
            source="extension",
        )
        return {"application": rec, "linked_job_id": ""}

    @app.post("/api/extension/learn-profile")
    def extension_learn_profile(req: ExtensionLearnRequest) -> dict[str, Any]:
        """将用户在网页表单里手动补填的字段按「大项 › 小项 › 子字段」精准回写到结构化求职资料。"""
        from .autofill import guess_field

        prof = load_autofill_profile(app.state.autofill_profile_path)
        basic_extra = dict(prof.get("basic_extra_fields") or {})
        education = [dict(e, extraFields=dict(e.get("extraFields") or {})) for e in (prof.get("education") or [])]
        experience = [dict(e, extraFields=dict(e.get("extraFields") or {})) for e in (prof.get("experience") or [])]
        projects = [dict(p, extraFields=dict(p.get("extraFields") or {})) for p in (prof.get("projects") or [])]
        awards = [dict(a, extraFields=dict(a.get("extraFields") or {})) for a in (prof.get("awards") or [])]
        custom_sections = [
            {
                "id": str(s.get("id") or f"sec-{idx + 1}"),
                "title": str(s.get("title") or "").strip(),
                "items": [
                    {
                        "id": str(it.get("id") or f"item-{idx + 1}-{j + 1}"),
                        "title": str(it.get("title") or "").strip(),
                        "fields": dict(it.get("fields") or {}),
                    }
                    for j, it in enumerate(s.get("items") or [])
                    if isinstance(it, dict)
                ],
            }
            for idx, s in enumerate(prof.get("custom_sections") or [])
            if isinstance(s, dict) and str(s.get("title") or "").strip()
        ]
        standard_keys = {f["key"] for f in PROFILE_FIELDS}
        added_standard: list[str] = []
        added_custom: list[str] = []

        def _find_or_create(rows, key_field, group_name, prefix, occurrence):
            matches = [r for r in rows if r.get(key_field, "").strip() == group_name]
            if occurrence <= len(matches):
                return matches[occurrence - 1]
            # 若仅有 1 条同名记录但前端传的是卡片总序号（如第 2 段教育经历传了 occurrence=2），直接复用已有同名记录，不报 422
            if matches and occurrence > len(matches) + 1:
                return matches[-1]
            if len(rows) >= 20:
                raise HTTPException(422, "该区块记录数已达到上限（最多 20 条）")
            serial = len(rows) + 1
            while any(r.get("id") == f"{prefix}-{serial}" for r in rows):
                serial += 1
            row = {"id": f"{prefix}-{serial}", key_field: group_name}
            rows.append(row)
            added_standard.append(f"{section}·{group}·{key_field}")
            return row

        section_specs: dict[str, tuple[list[dict[str, Any]], str, str, tuple[tuple[str, tuple[str, ...]], ...]]] = {
            "教育经历": (education, "school", "edu", (
                ("school", ("学校", "院校")),
                ("college", ("学院", "院系")),
                ("educationType", ("学习形式", "学历类型", "培养方式", "是否全日制")),
                ("major", ("专业名称", "专业")),
                ("degree", ("学历", "学位")),
                ("gpa", ("成绩", "gpa", "绩点")),
                ("ranking", ("排名",)),
                ("startDate", ("开始时间", "入学时间")),
                ("endDate", ("结束时间", "毕业时间")),
                ("majorCourses", ("主修课程", "主要课程")),
            )),
            "实习经历": (experience, "company", "exp", (
                ("company", ("公司", "单位", "企业")),
                ("position", ("职位", "岗位", "职务")),
                ("startDate", ("开始时间", "入职时间")),
                ("endDate", ("结束时间", "离职时间")),
                ("description", ("描述", "内容", "职责", "工作", "工作职责", "工作内容")),
            )),
            "项目经历": (projects, "name", "proj", (
                ("name", ("项目名称", "项目名")),
                ("role", ("角色", "职责", "担任")),
                ("startDate", ("开始时间",)),
                ("endDate", ("结束时间",)),
                ("description", ("描述", "内容", "介绍", "成果", "项目描述", "项目中职责")),
            )),
            "奖项 / 荣誉": (awards, "name", "award", (
                ("name", ("获奖项", "奖项名称", "荣誉名称", "获奖名称", "证书名称")),
                ("date", ("获奖时间", "时间", "日期")),
                ("role", ("获奖级别", "级别", "等级", "角色")),
                ("description", ("描述", "说明", "详情")),
            )),
        }

        for item in req.fields[:80]:
            label = str(item.get("label") or "").strip()[:50]
            value = str(item.get("value") or "").strip()[:300]
            section = str(item.get("section") or "").strip()
            group = str(item.get("group") or "").strip()
            if not label or not value:
                continue

            # 1) 优先按「大项 › 小项」回写到对应的结构化子项数组（不存在时自动新建小项）
            spec = section_specs.get(section)
            if spec and group and not re.fullmatch(r"第\d+段", group):
                occurrence = item.get("occurrence", 1)
                if type(occurrence) is not int or not 1 <= occurrence <= 20 or len(group) > 200:
                    raise HTTPException(422, "无效的重复项")
                rows, key_field, prefix, field_map = spec
                row = _find_or_create(rows, key_field, group, prefix, occurrence)
                low = label.lower()
                matched_key = next((k for k, kws in field_map if any(low in (kw, kw + "名称", kw + "时间") for kw in kws)), "")
                if matched_key:
                    if req.overwrite or not str(row.get(matched_key) or "").strip():
                        row[matched_key] = value
                        tag = f"{section}·{group}#{occurrence}·{matched_key}"
                        if tag not in added_standard:
                            added_standard.append(tag)
                    continue
                # 属于该小项但不在标准子字段内（如研究方向、班级排名等），直接写入该小项的 extraFields
                # 跳过已被主字段包含的重复内容（如截断的描述、单个年份片段「就读时间: 2020」）
                if label in ("就读时间", "起止时间") and re.fullmatch(r"\d{1,4}", value):
                    continue
                is_dup_of_std = any(
                    isinstance(sv, str) and len(sv) >= 12 and (sv.startswith(value[:40]) or value.startswith(sv[:40]))
                    for sk, sv in row.items()
                    if sk not in ("id", "extraFields")
                )
                if is_dup_of_std:
                    continue
                row_extra = row.setdefault("extraFields", {})
                if req.overwrite or not str(row_extra.get(label) or "").strip():
                    row_extra[label] = value
                    tag = f"{section}·{group}#{occurrence}·{label}"
                    if tag not in added_custom:
                        added_custom.append(tag)
                continue

            # 2) 非内置大项（如「语言能力」「论文发表」「校园经历」「其它表单」等）：没有父项时自动新建父级大项与小项
            if not spec and section and section != "基本信息":
                target_sec = next((s for s in custom_sections if s["title"] == section), None)
                if not target_sec:
                    if len(custom_sections) >= 20:
                        raise HTTPException(422, "自定义大项数量已达上限（最多 20 个）")
                    target_sec = {"id": f"sec-{len(custom_sections) + 1}", "title": section, "items": []}
                    custom_sections.append(target_sec)
                item_title = group or "第1项"
                occurrence = item.get("occurrence", 1)
                if type(occurrence) is not int or not 1 <= occurrence <= 20:
                    occurrence = 1
                matches = [it for it in target_sec["items"] if it.get("title", "").strip() == item_title]
                if occurrence <= len(matches):
                    target_item = matches[occurrence - 1]
                elif matches and occurrence > len(matches) + 1:
                    target_item = matches[-1]
                else:
                    if len(target_sec["items"]) >= 20:
                        raise HTTPException(422, f"「{section}」条目数已达上限（最多 20 条）")
                    target_item = {
                        "id": f"item-{len(custom_sections)}-{len(target_sec['items']) + 1}",
                        "title": item_title,
                        "fields": {},
                    }
                    target_sec["items"].append(target_item)
                if req.overwrite or not str(target_item["fields"].get(label) or "").strip():
                    target_item["fields"][label] = value
                    tag = f"{section}·{item_title}·{label}"
                    if tag not in added_standard:
                        added_standard.append(tag)
                continue

            # 3) 基本信息：优先匹配标准字段，否则直接在「基本信息」下新建补充字段（如「年龄」）
            key = guess_field(label)
            if not spec and key and key in standard_keys and not group:
                if req.overwrite or not str(prof.get(key) or "").strip():
                    prof[key] = value
                    if key not in added_standard:
                        added_standard.append(key)
            else:
                if req.overwrite or not str(basic_extra.get(label) or "").strip():
                    basic_extra[label] = value
                    tag = f"基本信息·{label}"
                    if tag not in added_custom:
                        added_custom.append(tag)

        prof["education"] = education
        prof["experience"] = experience
        prof["projects"] = projects
        prof["awards"] = awards
        prof["custom_sections"] = custom_sections
        prof["basic_extra_fields"] = basic_extra
        prof["custom_fields"] = {}
        saved = save_autofill_profile(prof, app.state.autofill_profile_path)
        return {
            "ok": True,
            "added_standard": added_standard,
            "added_custom": added_custom,
            "total_saved": len(added_standard) + len(added_custom),
            "profile": saved,
        }

    # 构建后的前端静态资源
    if DIST_DIR.exists():
        app.mount("/assets", StaticFiles(directory=DIST_DIR / "assets"), name="assets")

        @app.get("/{full_path:path}")
        def spa(full_path: str):
            target = DIST_DIR / full_path
            if full_path and target.is_file():
                return FileResponse(target)
            return FileResponse(DIST_DIR / "index.html")

    return app


app = create_app()
