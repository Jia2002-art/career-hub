"""career-hub 的 MCP stdio 工具层（Python 标准库实现，零第三方依赖）。

设计要点：
- 直接调用 career_hub 底层模块，不依赖 Web 服务已启动；
- 只读工具可直接调用；所有写工具采用「两步确认」HITL：
  第一次调用返回操作预览 + requires_confirmation=true，不产生副作用；
  用户确认后带 confirm=true 再次调用才真正执行；
- 确定性护栏（去重、限流预算、版本只增不改）留在底层代码，不交给模型判断；
- stdout 只输出 JSON-RPC 消息，所有诊断日志走 stderr。
"""

from __future__ import annotations

import json
import sys
from datetime import datetime
from pathlib import Path
from typing import Any

from .applications import ApplicationStore
from .autofill import (
    DEFAULT_PROFILE_PATH as DEFAULT_AUTOFILL_PROFILE_PATH,
    load_profile as load_autofill_profile,
    profile_ready,
    save_profile as save_autofill_profile,
)
from .classifier import is_promotional_post
from .diagnostician import diagnose
from .jobs import DEFAULT_JOBS_DB, JobStore
from .pipeline import run_export, run_import, run_nowcoder
from .profile import Profile, match_post, profile_summary, suggest_from_favorites
from .resume_builder import build_resume, list_styles
from .resume_store import ResumeStore
from .store import Store

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_DB = ROOT / "data" / "career_hub.db"
DEFAULT_RESUME_DB = ROOT / "data" / "resumes.db"
DEFAULT_EXPORT_DIR = ROOT / "data" / "exports"
DEFAULT_RAW_DIR = ROOT / "data" / "raw"
PROTOCOL_VERSION = "2024-11-05"
SERVER_INFO = {"name": "career-hub", "version": "1.0.0"}


def _ok(data: Any) -> dict[str, Any]:
    return {
        "content": [{"type": "text", "text": json.dumps(data, ensure_ascii=False, indent=2)}],
        "isError": False,
    }


def _fail(message: str) -> dict[str, Any]:
    return {"content": [{"type": "text", "text": message}], "isError": True}


def _pending(action: str, preview: dict[str, Any]) -> dict[str, Any]:
    return _ok({
        "requires_confirmation": True,
        "action": action,
        "preview": preview,
        "hint": "请向用户展示 preview 中的操作摘要，得到明确同意后带 confirm=true 重新调用本工具。",
    })


def _schema(properties: dict[str, Any], required: list[str] | None = None) -> dict[str, Any]:
    return {
        "type": "object",
        "properties": properties,
        "required": required or [],
        "additionalProperties": False,
    }


class MCPServer:
    """可独立实例化的 MCP 处理器，便于离线测试。"""

    def __init__(
        self,
        store: Store | None = None,
        resumes: ResumeStore | None = None,
        export_dir: Path = DEFAULT_EXPORT_DIR,
        raw_dir: Path = DEFAULT_RAW_DIR,
        apps: ApplicationStore | None = None,
        jobs: JobStore | None = None,
        autofill_profile_path: Path = DEFAULT_AUTOFILL_PROFILE_PATH,
    ) -> None:
        self.store = store or Store(DEFAULT_DB)
        self.resumes = resumes or ResumeStore(DEFAULT_RESUME_DB)
        self.apps = apps or ApplicationStore(self.resumes.db_path, resumes=self.resumes)
        self.jobs = jobs or JobStore(DEFAULT_JOBS_DB, applications=self.apps, resumes=self.resumes)
        self.autofill_profile_path = Path(autofill_profile_path)
        self.export_dir = export_dir
        self.raw_dir = raw_dir

    def tools(self) -> list[dict[str, Any]]:
        return [
            {
                "name": "search_posts",
                "description": "按内容类型/岗位/技术栈/公司/关键词检索已入库帖子，返回列表与摘要（不含超长正文）。",
                "inputSchema": _schema({
                    "content_type": {"type": "string", "description": "面经/简历/实习经历/项目经历/秋招流程/其他"},
                    "track": {"type": "string", "description": "岗位方向标签"},
                    "tech": {"type": "string", "description": "技术栈标签，如 Redis、Agent"},
                    "company": {"type": "string", "description": "公司名，已做别名归一"},
                    "q": {"type": "string", "description": "全文关键词"},
                    "limit": {"type": "integer", "minimum": 1, "maximum": 100, "default": 20},
                }),
            },
            {
                "name": "get_post_detail",
                "description": "按 fingerprint 获取单篇帖子的完整正文、标签与原文链接。",
                "inputSchema": _schema({"fingerprint": {"type": "string"}}, ["fingerprint"]),
            },
            {
                "name": "get_stats",
                "description": "获取帖子总数、内容类型/岗位/技术栈/公司/招聘季分布与导入记录。",
                "inputSchema": _schema({}),
            },
            {
                "name": "list_snippets",
                "description": "获取从帖子中抽取的实习/项目经历描述与量化改写范例，可按技术栈或类型过滤。",
                "inputSchema": _schema({
                    "tech": {"type": "string"},
                    "kind": {"type": "string", "description": "实习/项目"},
                }),
            },
            {
                "name": "diagnose_resume",
                "description": "用规则引擎+素材库范例对简历做逐条诊断，输出规则编号、原文证据、扣分与改写范例；只读，不保存版本。",
                "inputSchema": _schema({
                    "content": {"type": "string", "description": "简历全文，与 resume_id 二选一"},
                    "resume_id": {"type": "string"},
                    "version": {"type": "integer", "minimum": 1},
                    "target_role": {"type": "string", "description": "目标岗位，如 后端开发 / AI应用开发"},
                }),
            },
            {
                "name": "list_resumes",
                "description": "列出已保存的简历及其当前版本号、目标岗位。",
                "inputSchema": _schema({}),
            },
            {
                "name": "get_resume",
                "description": "读取指定简历某版本的完整正文内容（不传 version 默认读当前版本），用于逐条审阅或润色修改。",
                "inputSchema": _schema({
                    "resume_id": {"type": "string", "description": "简历 id（先通过 list_resumes 获取）"},
                    "version": {"type": "integer", "minimum": 1, "description": "版本号，可选，默认当前版本"},
                }, ["resume_id"]),
            },
            {
                "name": "list_resume_styles",
                "description": "列出可用的简历风格档案（章节顺序、改写规则、篇幅上限、素材库范例引用）。",
                "inputSchema": _schema({}),
            },
            {
                "name": "build_resume",
                "description": "按指定风格重排/改写简历草稿，返回 Markdown、逐条变更（改前/改后/规则）与待补清单；只读，不写库。要保存请再调 create_resume 或 save_resume_version（需确认）。",
                "inputSchema": _schema({
                    "content": {"type": "string", "description": "简历草稿全文，与 resume_id 二选一"},
                    "resume_id": {"type": "string"},
                    "version": {"type": "integer", "minimum": 1},
                    "style_id": {"type": "string", "default": "backend-impact",
                                 "description": "backend-impact / ai-app / fresh-1page / ats-plain"},
                    "target_role": {"type": "string", "description": "目标岗位，用于推荐风格"},
                }),
            },
            {
                "name": "export_resume_pdf",
                "description": "使用 ZJU XeLaTeX 简历模板将已保存的简历版本渲染为 PDF，并关联为该版本的 PDF 原件，返回页数、大小和下载链接。",
                "inputSchema": _schema({
                    "resume_id": {"type": "string", "description": "简历 id"},
                    "version": {"type": "integer", "minimum": 1, "description": "版本号，可选，默认当前版本"},
                    "include_photo": {"type": "boolean", "default": True, "description": "是否包含证件照"},
                }, ["resume_id"]),
            },
            {
                "name": "compare_versions",
                "description": "对比同一份简历的两个版本，返回行级 diff。",
                "inputSchema": _schema(
                    {"resume_id": {"type": "string"}, "v1": {"type": "integer", "minimum": 1},
                     "v2": {"type": "integer", "minimum": 1}},
                    ["resume_id", "v1", "v2"],
                ),
            },
            {
                "name": "nowcoder_collect",
                "description": "【写操作·需确认】低频增量采集牛客公开面经。保守上限：间隔>=2秒、详情<=10篇、总请求<=16次，命中429/403立即停止。",
                "inputSchema": _schema({
                    "query": {"type": "string", "description": "搜索关键词，如 字节 后端 面经"},
                    "max_details": {"type": "integer", "minimum": 1, "maximum": 10, "default": 6},
                    "max_requests": {"type": "integer", "minimum": 1, "maximum": 16, "default": 12},
                    "delay": {"type": "number", "minimum": 2.0, "maximum": 10.0, "default": 2.0},
                    "no_tag": {"type": "boolean", "default": False, "description": "不限定面经标签，便于搜简历/项目帖"},
                    "confirm": {"type": "boolean", "default": False},
                }, ["query"]),
            },
            {
                "name": "import_files",
                "description": "【写操作·需确认】导入本地 JSON/CSV/Markdown/TXT/HTML 帖子文件，自动去重分类并导出。",
                "inputSchema": _schema({
                    "paths": {"type": "array", "items": {"type": "string"}, "minItems": 1},
                    "confirm": {"type": "boolean", "default": False},
                }, ["paths"]),
            },
            {
                "name": "create_resume",
                "description": "【写操作·需确认】新建一份简历及初始版本（v1）。",
                "inputSchema": _schema({
                    "title": {"type": "string", "default": "我的简历"},
                    "content": {"type": "string", "minLength": 10},
                    "target_role": {"type": "string", "default": ""},
                    "note": {"type": "string", "default": "初始版本"},
                    "confirm": {"type": "boolean", "default": False},
                }, ["content"]),
            },
            {
                "name": "save_resume_version",
                "description": "【写操作·需确认】保存简历新版本；版本只增不改，历史不删除。",
                "inputSchema": _schema({
                    "resume_id": {"type": "string"},
                    "content": {"type": "string", "minLength": 10},
                    "note": {"type": "string", "default": ""},
                    "title": {"type": "string"},
                    "target_role": {"type": "string"},
                    "confirm": {"type": "boolean", "default": False},
                }, ["resume_id", "content"]),
            },
            {
                "name": "rollback_resume",
                "description": "【写操作·需确认】基于指定历史版本新建一版内容，不删除任何历史版本。",
                "inputSchema": _schema({
                    "resume_id": {"type": "string"},
                    "version": {"type": "integer", "minimum": 1},
                    "note": {"type": "string", "default": ""},
                    "confirm": {"type": "boolean", "default": False},
                }, ["resume_id", "version"]),
            },
            {
                "name": "get_profile",
                "description": (
                    "读取用户求职画像（目标岗位/技术栈/目标公司/招聘季/内容类型/关键词），"
                    "返回画像摘要、命中的帖子榜（含匹配度与命中标签）以及从收藏聚合出的偏好建议。"
                ),
                "inputSchema": _schema({}),
            },
            {
                "name": "update_profile",
                "description": (
                    "【写操作·需确认】更新用户求职画像。只覆盖传入的字段，未传的字段保持不变；"
                    "传空数组表示清空该字段。画像只影响帖子匹配标记，不改帖子或简历数据。"
                ),
                "inputSchema": _schema({
                    "target_roles": {"type": "array", "items": {"type": "string"}, "description": "目标岗位，如 后端开发、AI应用开发"},
                    "tech_stack": {"type": "array", "items": {"type": "string"}, "description": "技术栈偏好，如 Agent、RAG、Python"},
                    "companies": {"type": "array", "items": {"type": "string"}, "description": "目标公司"},
                    "seasons": {"type": "array", "items": {"type": "string"}, "description": "关注招聘季：春招/秋招/实习"},
                    "content_types": {"type": "array", "items": {"type": "string"}, "description": "想看的内容类型：面经/简历/项目经历/实习经历/秋招流程"},
                    "keywords": {"type": "array", "items": {"type": "string"}, "description": "自由关键词（匹配标题与正文）"},
                    "confirm": {"type": "boolean", "default": False},
                }),
            },
            {
                "name": "list_applications",
                "description": "查询投递记录（公司、岗位、渠道、投递日期、绑定的简历版本、当前阶段与阶段事件时间线），可按状态/关键词筛选。",
                "inputSchema": _schema({
                    "status": {"type": "string", "description": "全部 all / 进行中 active / offer / 未通过 rejected / 已放弃 withdrawn / 草稿 draft", "default": "all"},
                    "q": {"type": "string", "description": "按公司/岗位/渠道/备注关键词过滤", "default": ""},
                }),
            },
            {
                "name": "application_stats",
                "description": "投递漏斗与简历版本效果统计：投递数、各阶段到达数与转化率、每个简历版本的初筛通过率/进面/Offer、渠道与月度分布，以及基于规则生成的针对性调整建议。",
                "inputSchema": _schema({}),
            },
            {
                "name": "add_application",
                "description": "【写操作·需确认】新增一条投递记录并绑定所用简历版本；不传版本号时取该简历当前版本。",
                "inputSchema": _schema({
                    "company": {"type": "string", "description": "公司名称"},
                    "position": {"type": "string", "default": "", "description": "岗位"},
                    "channel": {"type": "string", "default": "", "description": "投递渠道：官网/内推/BOSS直聘/牛客 等"},
                    "applied_at": {"type": "string", "default": "", "description": "投递日期 YYYY-MM-DD，默认今天"},
                    "resume_id": {"type": "string", "default": "", "description": "投递所用简历 id"},
                    "resume_version": {"type": "integer", "description": "投递所用简历版本号；不填取当前版本"},
                    "note": {"type": "string", "default": ""},
                    "url": {"type": "string", "default": "", "description": "职位/投递链接"},
                    "confirm": {"type": "boolean", "default": False},
                }, ["company"]),
            },
            {
                "name": "advance_application",
                "description": "【写操作·需确认】推进某条投递记录到下一阶段（或指定阶段），记录日期与事件；到达 Offer 会自动标记结果。",
                "inputSchema": _schema({
                    "app_id": {"type": "string", "description": "投递记录 id"},
                    "stage": {"type": "string", "default": "", "description": "可选：screening/written/interview1/interview2/final/offer；不填则推进到下一阶段"},
                    "date": {"type": "string", "default": "", "description": "发生日期 YYYY-MM-DD，默认今天"},
                    "note": {"type": "string", "default": ""},
                    "confirm": {"type": "boolean", "default": False},
                }, ["app_id"]),
            },
            {
                "name": "list_job_recommendations",
                "description": "查询职位推荐列表（已自动排除已投递与已屏蔽公司，按表内更新时间倒序），返回统计与职位详情（公司、岗位、地点、内推码、链接）。",
                "inputSchema": _schema({
                    "q": {"type": "string", "default": "", "description": "按公司/岗位/地点/备注关键词筛选"},
                    "limit": {"type": "integer", "default": 20, "minimum": 1, "maximum": 100},
                }),
            },
            {
                "name": "list_job_sources",
                "description": "列出已配置的职位信息源（名称、地址、类型、启用状态、上次拉取状态）与当前屏蔽公司列表。",
                "inputSchema": _schema({}),
            },
            {
                "name": "fetch_job_sources",
                "description": "【写操作·需确认】拉取职位信息源并自动去重入库；不传 source_id 则拉取全部已启用源。",
                "inputSchema": _schema({
                    "source_id": {"type": "string", "default": "", "description": "可选：指定单个信息源 id"},
                    "confirm": {"type": "boolean", "default": False},
                }),
            },
            {
                "name": "block_company",
                "description": "【写操作·需确认】屏蔽或取消屏蔽某家公司，屏蔽后该公司职位不再出现在职位推荐列表。",
                "inputSchema": _schema({
                    "company": {"type": "string", "description": "公司名称"},
                    "reason": {"type": "string", "default": "不感兴趣"},
                    "unblock": {"type": "boolean", "default": False, "description": "传 true 表示恢复/取消屏蔽"},
                    "confirm": {"type": "boolean", "default": False},
                }, ["company"]),
            },
            {
                "name": "get_autofill_profile",
                "description": "读取本地结构化求职资料库（个人基本信息、多段教育/实习/项目经历、技能、获奖、证书与自定义字段），供网申填表与浏览器扩展同步使用。",
                "inputSchema": _schema({}),
            },
            {
                "name": "update_autofill_profile",
                "description": "【写操作·需确认】更新本地结构化求职资料库。只覆盖传入的字段，未传字段保持不变。",
                "inputSchema": _schema({
                    "name": {"type": "string"},
                    "gender": {"type": "string"},
                    "phone": {"type": "string"},
                    "email": {"type": "string"},
                    "birthday": {"type": "string"},
                    "political_status": {"type": "string"},
                    "wechat": {"type": "string"},
                    "ethnicity": {"type": "string"},
                    "hometown": {"type": "string"},
                    "school": {"type": "string"},
                    "major": {"type": "string"},
                    "degree": {"type": "string"},
                    "graduation_year": {"type": "string"},
                    "target_city": {"type": "string"},
                    "current_city": {"type": "string"},
                    "target_position": {"type": "string"},
                    "referral_code": {"type": "string"},
                    "available_time": {"type": "string"},
                    "github": {"type": "string"},
                    "self_evaluation": {"type": "string"},
                    "hobbies": {"type": "string"},
                    "resume_id": {"type": "string"},
                    "education": {"type": "array", "items": {"type": "object"}},
                    "experience": {"type": "array", "items": {"type": "object"}},
                    "projects": {"type": "array", "items": {"type": "object"}},
                    "awards": {"type": "array", "items": {"type": "object"}},
                    "certifications": {"type": "array", "items": {"type": "object"}},
                    "skills": {"type": "array", "items": {"type": "string"}},
                    "custom_fields": {"type": "object"},
                    "confirm": {"type": "boolean", "default": False},
                }),
            },
        ]

    def call_tool(self, name: str, args: dict[str, Any]) -> dict[str, Any]:
        try:
            return self._dispatch(name, args or {})
        except KeyError as exc:
            return _fail(f"缺少必填参数：{exc}")
        except Exception as exc:
            return _fail(f"工具 {name} 执行失败：{exc}")

    def _dispatch(self, name: str, a: dict[str, Any]) -> dict[str, Any]:
        if name == "search_posts":
            q = str(a.get("q", "")).strip().lower()
            items = []
            for p in self.store.load_posts():
                if is_promotional_post(p):
                    continue
                if a.get("content_type") and p.content_type != a["content_type"]:
                    continue
                if a.get("track") and a["track"] not in p.job_tracks:
                    continue
                if a.get("tech") and a["tech"] not in p.tech_stack:
                    continue
                if a.get("company") and a["company"] not in p.companies:
                    continue
                if q and q not in (p.title + p.content).lower():
                    continue
                d = p.to_dict()
                d["content_preview"] = d["content"][:260]
                d["content"] = ""
                items.append(d)
            limit = min(max(1, int(a.get("limit", 20))), 100)
            return _ok({"total": len(items), "items": items[:limit]})

        if name == "get_post_detail":
            fp = a["fingerprint"]
            for p in self.store.load_posts():
                if p.fingerprint == fp:
                    return _ok(p.to_dict())
            return _fail(f"帖子不存在：{fp}")

        if name == "get_stats":
            return _ok(self.store.stats())

        if name == "get_profile":
            posts = self.store.load_posts()
            prof = Profile.from_dict(self.store.load_profile())
            pairs = [(p, match_post(p, prof)) for p in posts] if not prof.is_empty else []
            matched = [(p, m) for p, m in pairs if m["matched"]]
            return _ok({
                "profile": prof.to_dict(),
                "is_empty": prof.is_empty,
                "summary": profile_summary(prof),
                "matched_posts": len(matched),
                "total_posts": len(posts),
                "top_matches": [
                    {
                        "fingerprint": p.fingerprint,
                        "title": p.title,
                        "content_type": p.content_type,
                        "percent": m["percent"],
                        "hits": [h["label"] for h in m["hits"]],
                    }
                    for p, m in sorted(matched, key=lambda x: -x[1]["score"])[:10]
                ],
                "suggestions": suggest_from_favorites(posts, self.store.favorites(), prof),
            })

        if name == "update_profile":
            current = Profile.from_dict(self.store.load_profile())
            fields = ("target_roles", "tech_stack", "companies", "seasons", "content_types", "keywords")
            merged = current.to_dict()
            # 只覆盖显式传入的字段；空数组表示清空该字段；未传的字段保持原值
            for f in fields:
                if f in a and a[f] is not None:
                    merged[f] = a[f]
            new_prof = Profile.from_dict(merged)
            preview = {
                "before": profile_summary(current),
                "after": profile_summary(new_prof),
                "action": "保存用户画像（仅影响帖子匹配标记与高亮，不改帖子/简历数据）",
            }
            if not a.get("confirm"):
                return _pending(name, preview)
            data = new_prof.to_dict()
            data["updated_at"] = datetime.now().isoformat(timespec="seconds")
            self.store.save_profile(data)
            posts = self.store.load_posts()
            matched_n = 0 if new_prof.is_empty else sum(
                1 for p in posts if match_post(p, new_prof)["matched"]
            )
            return _ok({
                "profile": data,
                "summary": profile_summary(new_prof),
                "matched_posts": matched_n,
            })

        if name == "list_snippets":
            items = [s.to_dict() for s in self.store.load_snippets()]
            if a.get("tech"):
                items = [s for s in items if a["tech"] in s.get("tech_stack", [])]
            if a.get("kind"):
                items = [s for s in items if s.get("kind") == a["kind"]]
            return _ok({"total": len(items), "items": items})

        if name == "diagnose_resume":
            content = a.get("content") or ""
            role = a.get("target_role", "")
            if a.get("resume_id"):
                r = self.resumes.get_resume(a["resume_id"])
                if not r:
                    return _fail("简历不存在")
                ver_no = a.get("version") or r["current_version"]
                ver = self.resumes.get_version(a["resume_id"], ver_no)
                if not ver:
                    return _fail("版本不存在")
                content = content or ver["content"]
                role = role or r.get("target_role", "")
            if not content.strip():
                return _fail("请提供 content 或 resume_id")
            return _ok(diagnose(content, role, self.store))

        if name == "list_resumes":
            return _ok({"items": self.resumes.list_resumes()})

        if name == "get_resume":
            r = self.resumes.get_resume(a["resume_id"])
            if not r:
                return _fail("简历不存在")
            ver_no = a.get("version") or r["current_version"]
            ver = next((v for v in r["versions"] if v["version"] == ver_no), None)
            if not ver:
                return _fail(f"版本 v{ver_no} 不存在")
            return _ok({
                "resume_id": r["id"],
                "title": r["title"],
                "target_role": r["target_role"],
                "current_version": r["current_version"],
                "version": ver["version"],
                "note": ver.get("note", ""),
                "content": ver["content"],
                "chars": len(ver["content"]),
            })

        if name == "list_resume_styles":
            return _ok(list_styles(self.store))

        if name == "build_resume":
            content = a.get("content") or ""
            role = a.get("target_role", "")
            if a.get("resume_id"):
                r = self.resumes.get_resume(a["resume_id"])
                if not r:
                    return _fail("简历不存在")
                ver_no = a.get("version") or r["current_version"]
                ver = self.resumes.get_version(a["resume_id"], ver_no)
                if not ver:
                    return _fail("版本不存在")
                content = content or ver["content"]
                role = role or r.get("target_role", "")
            if not content.strip():
                return _fail("请提供 content 或 resume_id")
            return _ok(build_resume(content, a.get("style_id", "backend-impact"), role, self.store))

        if name == "export_resume_pdf":
            from .resume_pdf_export import PdfExportError, render_resume_pdf

            r = self.resumes.get_resume(a["resume_id"])
            if not r:
                return _fail("简历不存在")
            ver_no = a.get("version") or r["current_version"]
            ver = next((v for v in r["versions"] if v["version"] == ver_no), None)
            if not ver:
                return _fail(f"版本 v{ver_no} 不存在")
            try:
                rendered = render_resume_pdf(
                    ver["content"],
                    title=r["title"],
                    target_role=r.get("target_role", ""),
                    profile=load_autofill_profile(self.autofill_profile_path),
                    include_photo=bool(a.get("include_photo", True)),
                )
            except PdfExportError as exc:
                return _fail(str(exc))
            safe_title = "".join(c for c in (r["title"] or "resume") if c not in '\\/:*?"<>|').strip() or "resume"
            file_name = f"{safe_title}_v{ver_no}.pdf"
            self.resumes.attach_file(r["id"], ver_no, {
                "data": rendered["pdf_bytes"],
                "filename": file_name,
                "size": rendered["size"],
                "pages": rendered["pages"],
                "ocr_used": False,
            })
            view_url = f"/api/resumes/{r['id']}/versions/{ver_no}/file"
            return _ok({
                "resume_id": r["id"],
                "version": ver_no,
                "file_name": file_name,
                "size": rendered["size"],
                "pages": rendered["pages"],
                "engine": rendered["engine"],
                "view_url": view_url,
                "download_url": f"{view_url}?download=1",
            })

        if name == "compare_versions":
            data = self.resumes.compare(a["resume_id"], int(a["v1"]), int(a["v2"]))
            return _ok(data) if data else _fail("版本不存在")

        if name == "nowcoder_collect":
            preview = {
                "query": a["query"],
                "max_details": min(max(1, int(a.get("max_details", 6))), 10),
                "max_requests": min(max(1, int(a.get("max_requests", 12))), 16),
                "delay_seconds": max(2.0, float(a.get("delay", 2.0))),
                "no_tag": bool(a.get("no_tag", False)),
                "risk_note": "向牛客公开接口发起少量 GET/POST 请求，命中限流将立即停止；已入库帖子自动跳过。",
            }
            if not a.get("confirm"):
                return _pending(name, preview)
            result = run_nowcoder(
                self.store,
                queries=[preview["query"]],
                pages=1,
                max_details=preview["max_details"],
                delay=preview["delay_seconds"],
                max_requests=preview["max_requests"],
                tag_id=None if preview["no_tag"] else 818,
                raw_dir=self.raw_dir,
            )
            run_export(self.store, self.export_dir)
            return _ok(result)

        if name == "import_files":
            paths = [Path(p).resolve() for p in a["paths"]]
            preview = {"paths": [str(p) for p in paths], "missing": [str(p) for p in paths if not p.exists()]}
            if not a.get("confirm"):
                return _pending(name, preview)
            if preview["missing"]:
                return _fail("路径不存在：" + ", ".join(preview["missing"]))
            result = run_import(self.store, paths, source="mcp_import")
            run_export(self.store, self.export_dir)
            return _ok(result)

        if name == "create_resume":
            content = a["content"]
            preview = {
                "title": a.get("title", "我的简历"),
                "target_role": a.get("target_role", ""),
                "chars": len(content),
                "note": a.get("note", "初始版本"),
            }
            if not a.get("confirm"):
                return _pending(name, preview)
            return _ok(self.resumes.create_resume(
                preview["title"], content, preview["target_role"], preview["note"]
            ))

        if name == "save_resume_version":
            content = a["content"]
            preview = {
                "resume_id": a["resume_id"],
                "chars": len(content),
                "note": a.get("note", ""),
                "action": "追加一个新版本，历史版本保留",
            }
            if not a.get("confirm"):
                return _pending(name, preview)
            data = self.resumes.save_version(
                a["resume_id"], content, a.get("note", ""), a.get("title"), a.get("target_role")
            )
            return _ok(data) if data else _fail("简历不存在")

        if name == "rollback_resume":
            preview = {
                "resume_id": a["resume_id"],
                "target_version": int(a["version"]),
                "note": a.get("note", ""),
                "action": "基于历史版本新建一版，不删除历史",
            }
            if not a.get("confirm"):
                return _pending(name, preview)
            data = self.resumes.rollback(a["resume_id"], int(a["version"]), a.get("note", ""))
            return _ok(data) if data else _fail("简历或版本不存在")

        if name == "list_applications":
            status = str(a.get("status") or "").strip().lower()
            q = str(a.get("q") or "")
            items = self.apps.list(status="" if status in ("", "all", "draft") else status, q=q)
            if status == "draft":
                items = [r for r in items if r["needs_review"]]
            light = [{
                k: r.get(k) for k in (
                    "id", "company", "position", "channel", "applied_at", "resume_id", "resume_version",
                    "resume_label", "outcome", "outcome_label", "highest_stage", "highest_stage_label",
                    "stage_text", "status_label", "note", "url", "source", "needs_review",
                    "events", "days_since_last", "stale",
                )
            } for r in items[:100]]
            return _ok({"total": len(items), "drafts": len(self.apps.drafts()), "items": light})

        if name == "application_stats":
            return _ok(self.apps.stats())

        if name == "add_application":
            payload = {
                "company": a.get("company", ""),
                "position": a.get("position", ""),
                "channel": a.get("channel", ""),
                "applied_at": a.get("applied_at", ""),
                "resume_id": a.get("resume_id", ""),
                "resume_version": a.get("resume_version"),
                "note": a.get("note", ""),
                "url": a.get("url", ""),
            }
            preview = {
                "company": payload["company"],
                "position": payload["position"],
                "channel": payload["channel"],
                "applied_at": payload["applied_at"] or "今天",
                "resume_id": payload["resume_id"],
                "resume_version": payload["resume_version"] if payload["resume_version"] is not None else "（取该简历当前版本）",
                "action": "新增一条投递记录，从「投递」阶段计入统计",
            }
            if not a.get("confirm"):
                return _pending(name, preview)
            try:
                rec = self.apps.create(payload, source="mcp")
            except ValueError as exc:
                return _fail(str(exc))
            dup = self.apps.find_similar(rec["company"], rec["position"])
            if dup and dup["id"] == rec["id"]:
                dup = None
            return _ok({
                "application": rec,
                "possible_duplicate": ({
                    "id": dup["id"], "company": dup["company"], "position": dup["position"],
                    "applied_at": dup["applied_at"], "stage": dup["stage_text"],
                } if dup else None),
            })

        if name == "advance_application":
            rec = self.apps.get(str(a.get("app_id") or ""))
            if not rec:
                return _fail("投递记录不存在")
            stage = str(a.get("stage") or "") or rec.get("next_stage") or ""
            preview = {
                "app_id": rec["id"],
                "company": rec["company"],
                "position": rec["position"],
                "from": rec["highest_stage_label"],
                "to": stage or "（已是最后阶段）",
                "date": a.get("date") or "今天",
                "action": "追加阶段事件（可跳过中间阶段）",
            }
            if not a.get("confirm"):
                return _pending(name, preview)
            try:
                return _ok(self.apps.advance(rec["id"], stage or None, a.get("date", ""), a.get("note", "")))
            except ValueError as exc:
                return _fail(str(exc))

        if name == "list_job_recommendations":
            q = str(a.get("q") or "")
            limit = min(max(1, int(a.get("limit", 20))), 100)
            return _ok(self.jobs.recommendations(q=q, limit=limit))

        if name == "list_job_sources":
            return _ok({
                "sources": self.jobs.list_sources(),
                "blocked_companies": self.jobs.list_blocked(),
            })

        if name == "fetch_job_sources":
            sid = str(a.get("source_id") or "").strip()
            if sid:
                src = self.jobs.get_source(sid)
                if not src:
                    return _fail("信息源不存在")
                preview = {"mode": "single", "source_id": sid, "name": src["name"], "url": src["url"]}
            else:
                enabled = [s for s in self.jobs.list_sources() if s["enabled"]]
                preview = {
                    "mode": "all_enabled",
                    "count": len(enabled),
                    "sources": [s["name"] for s in enabled],
                }
            if not a.get("confirm"):
                return _pending(name, preview)
            if sid:
                return _ok(self.jobs.fetch_source(sid))
            return _ok({"items": self.jobs.fetch_all()})

        if name == "block_company":
            company = str(a.get("company") or "").strip()
            if not company:
                return _fail("公司名称不能为空")
            unblock = bool(a.get("unblock", False))
            preview = {
                "company": company,
                "action": "取消屏蔽（恢复推荐）" if unblock else f"屏蔽该公司（原因：{a.get('reason') or '不感兴趣'}）",
            }
            if not a.get("confirm"):
                return _pending(name, preview)
            if unblock:
                from .jobs import norm_company
                return _ok({"company": company, "unblocked": self.jobs.unblock_company(norm_company(company))})
            return _ok(self.jobs.block_company(company, str(a.get("reason") or "不感兴趣")))

        if name == "get_autofill_profile":
            prof = load_autofill_profile(self.autofill_profile_path)
            return _ok({"profile": prof, "ready": profile_ready(prof)})

        if name == "update_autofill_profile":
            current = load_autofill_profile(self.autofill_profile_path)
            patch = {k: v for k, v in a.items() if k != "confirm" and v is not None}
            if not patch:
                return _fail("请至少提供一个要更新的资料字段")
            merged = {**current, **patch}
            if isinstance(patch.get("custom_fields"), dict):
                merged["custom_fields"] = {**(current.get("custom_fields") or {}), **patch["custom_fields"]}
            preview = {
                "updated_fields": sorted(patch.keys()),
                "education_count": len(merged.get("education") or []),
                "experience_count": len(merged.get("experience") or []),
                "projects_count": len(merged.get("projects") or []),
                "skills_count": len(merged.get("skills") or []),
            }
            if not a.get("confirm"):
                return _pending(name, preview)
            saved = save_autofill_profile(merged, self.autofill_profile_path)
            return _ok({"profile": saved, "ready": profile_ready(saved)})

        return _fail(f"未知工具：{name}")

    def handle(self, msg: dict[str, Any]) -> dict[str, Any] | None:
        """处理一条 JSON-RPC 消息；通知类消息返回 None。"""
        method = msg.get("method")
        mid = msg.get("id")
        params = msg.get("params") or {}

        if method == "initialize":
            return {
                "jsonrpc": "2.0", "id": mid,
                "result": {
                    "protocolVersion": PROTOCOL_VERSION,
                    "capabilities": {"tools": {"listChanged": False}},
                    "serverInfo": SERVER_INFO,
                },
            }
        if method == "notifications/initialized" or method == "initialized" or mid is None:
            return None
        if method == "tools/list":
            return {"jsonrpc": "2.0", "id": mid, "result": {"tools": self.tools()}}
        if method == "tools/call":
            name = params.get("name", "")
            args = params.get("arguments") or {}
            return {"jsonrpc": "2.0", "id": mid, "result": self.call_tool(name, args)}
        return {
            "jsonrpc": "2.0", "id": mid,
            "error": {"code": -32601, "message": f"Method not found: {method}"},
        }


def serve(server: MCPServer | None = None) -> None:
    """stdio 事件循环：每行一条 JSON-RPC 消息。"""
    if hasattr(sys.stdin, "reconfigure"):
        sys.stdin.reconfigure(encoding="utf-8")
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    handler = server or MCPServer()
    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        try:
            msg = json.loads(line)
        except json.JSONDecodeError as exc:
            print(json.dumps({
                "jsonrpc": "2.0", "id": None,
                "error": {"code": -32700, "message": f"Parse error: {exc}"},
            }, ensure_ascii=False), flush=True)
            continue
        response = handler.handle(msg)
        if response is not None:
            print(json.dumps(response, ensure_ascii=False), flush=True)


if __name__ == "__main__":
    serve()
