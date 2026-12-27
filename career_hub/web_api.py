"""career-hub 本地 Web 服务（FastAPI）。

只监听 127.0.0.1，数据全部在本机；牛客采集在 Web 侧强制保守参数。
"""

from __future__ import annotations

import json
from collections import Counter
from pathlib import Path
from typing import Any, Literal

from fastapi import FastAPI, HTTPException, Query
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from .classifier import season_group
from .diagnostician import diagnose
from .pipeline import run_export, run_import, run_nowcoder, run_refresh_images
from .resume_builder import build_resume, list_styles
from .resume_store import ResumeStore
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


def create_app(db_path: Path = DEFAULT_DB, resume_db_path: Path = DEFAULT_RESUME_DB,
               export_dir: Path = DEFAULT_EXPORT_DIR, raw_dir: Path = DEFAULT_RAW_DIR) -> FastAPI:
    store = Store(db_path)
    resumes = ResumeStore(resume_db_path)
    app = FastAPI(title="career-hub", version="1.0.0")
    app.state.store = store
    app.state.resumes = resumes
    app.state.export_dir = export_dir
    app.state.raw_dir = raw_dir

    app.add_middleware(
        CORSMiddleware,
        allow_origins=["http://127.0.0.1:5173", "http://localhost:5173"],
        allow_methods=["*"],
        allow_headers=["*"],
    )

    @app.get("/api/health")
    def health() -> dict[str, Any]:
        return {"status": "ok", "posts": store.stats()["posts"]}

    @app.get("/api/stats")
    def stats() -> dict[str, Any]:
        data = store.stats()
        data["season_groups"] = dict(Counter(season_group(p.seasons) for p in store.load_posts()))
        data["favorites"] = len(store.favorites())
        data["with_images"] = sum(1 for p in store.load_posts() if p.images)
        return data

    @app.get("/api/posts")
    def list_posts(
        content_type: str = "",
        track: str = "",
        tech: str = "",
        company: str = "",
        season: str = "",
        favorites_only: bool = False,
        q: str = "",
        limit: int = Query(50, ge=1, le=200),
        offset: int = Query(0, ge=0),
    ) -> dict[str, Any]:
        posts = store.load_posts()
        favs = set(store.favorites()) if favorites_only else set()
        q_low = q.strip().lower()
        filtered = []
        for p in posts:
            if content_type and p.content_type != content_type:
                continue
            if track and track not in p.job_tracks:
                continue
            if tech and tech not in p.tech_stack:
                continue
            if company and company not in p.companies:
                continue
            if season and season_group(p.seasons) != season:
                continue
            if favorites_only and p.fingerprint not in favs:
                continue
            if q_low and q_low not in (p.title + p.content).lower():
                continue
            filtered.append(p)
        total = len(filtered)
        page = filtered[offset:offset + limit]
        # 列表不返回超长正文，详情页单独取
        items = []
        for p in page:
            d = p.to_dict()
            d["content_preview"] = d["content"][:260]
            d["content"] = ""
            items.append(d)
        return {"total": total, "items": items}

    @app.get("/api/posts/{fingerprint}")
    def post_detail(fingerprint: str) -> dict[str, Any]:
        for p in store.load_posts():
            if p.fingerprint == fingerprint:
                return p.to_dict()
        raise HTTPException(404, "帖子不存在")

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

    # --- 简历与版本管理 ---
    @app.get("/api/resumes")
    def list_resumes() -> list[dict[str, Any]]:
        return resumes.list_resumes()

    @app.post("/api/resumes", status_code=201)
    def create_resume(req: ResumeCreate) -> dict[str, Any]:
        return resumes.create_resume(req.title, req.content, req.target_role, req.note)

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
