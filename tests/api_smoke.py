"""Web API 冒烟测试：先启动 python run.py web，再运行本脚本。"""

from __future__ import annotations

import json
import os
import sys
import time
import urllib.error
import urllib.parse
import urllib.request

BASE = os.environ.get("CAREER_HUB_BASE", "http://127.0.0.1:8000")


def req(method: str, path: str, body=None):
    data = json.dumps(body, ensure_ascii=False).encode("utf-8") if body is not None else None
    r = urllib.request.Request(
        BASE + path, data=data, method=method,
        headers={"Content-Type": "application/json"} if data else {},
    )
    with urllib.request.urlopen(r, timeout=15) as resp:
        raw = resp.read().decode("utf-8")
    try:
        return json.loads(raw)
    except json.JSONDecodeError:
        return raw


def req_raw(method: str, path: str, data: bytes, content_type: str):
    """发送原始字节请求（用于 PDF 上传），返回解析后的 JSON。"""
    r = urllib.request.Request(
        BASE + path, data=data, method=method, headers={"Content-Type": content_type},
    )
    with urllib.request.urlopen(r, timeout=60) as resp:
        return json.loads(resp.read().decode("utf-8"))


def make_minimal_pdf(text: str) -> bytes:
    """不依赖第三方库生成单页文字版 PDF（ASCII 文本，Helvetica）。"""
    stream = f"BT /F1 12 Tf 72 720 Td ({text}) Tj ET".encode("latin-1")
    objs = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 595 842] "
        b"/Resources << /Font << /F1 4 0 R >> >> /Contents 5 0 R >>",
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
        b"<< /Length " + str(len(stream)).encode() + b" >>\nstream\n" + stream + b"\nendstream",
    ]
    out = bytearray(b"%PDF-1.4\n")
    offsets = []
    for i, body in enumerate(objs, start=1):
        offsets.append(len(out))
        out += f"{i} 0 obj\n".encode() + body + b"\nendobj\n"
    xref = len(out)
    out += f"xref\n0 {len(objs) + 1}\n0000000000 65535 f \n".encode()
    for off in offsets:
        out += f"{off:010d} 00000 n \n".encode()
    out += (
        f"trailer\n<< /Size {len(objs) + 1} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF\n"
    ).encode()
    return bytes(out)


def wait_ready() -> None:
    for _ in range(20):
        try:
            req("GET", "/api/health")
            return
        except (urllib.error.URLError, ConnectionError):
            time.sleep(0.5)
    raise RuntimeError("服务未就绪")


def main() -> None:
    wait_ready()
    health = req("GET", "/api/health")
    stats = req("GET", "/api/stats")
    posts = req("GET", "/api/posts?limit=5")
    assert health["status"] == "ok"
    assert stats["posts"] == health["posts"] >= 10
    assert posts["total"] >= 10 and len(posts["items"]) == 5
    detail = req("GET", "/api/posts/" + posts["items"][0]["fingerprint"])
    assert detail["content"]
    snippets = req("GET", "/api/snippets")
    assert len(snippets) >= 3

    # 招聘季归组与筛选
    assert "season_groups" in stats and "favorites" in stats
    for g in ("实习", "秋招", "春招", "未标注"):
        res = req("GET", "/api/posts?season=" + urllib.parse.quote(g) + "&limit=100")
        assert res["total"] == stats["season_groups"].get(g, 0), (g, res["total"])

    # 收藏 / 只看收藏 / 取消收藏（结束后恢复原状态）
    fp = posts["items"][0]["fingerprint"]
    favs_before = set(req("GET", "/api/favorites")["fingerprints"])
    try:
        req("POST", f"/api/favorites/{fp}")
        assert fp in req("GET", "/api/favorites")["fingerprints"]
        only = req("GET", "/api/posts?favorites_only=true&limit=100")
        assert fp in {x["fingerprint"] for x in only["items"]}
    finally:
        req("DELETE", f"/api/favorites/{fp}")
        if fp in favs_before:
            req("POST", f"/api/favorites/{fp}")

    # 前端入口
    html = req("GET", "/")
    assert "<div id=\"app\"></div>" in html

    # 用户画像：保存 → 帖子带匹配标记 → 只看命中 → 收藏建议/选项 → 还原原画像
    prof_keys = ("target_roles", "tech_stack", "companies", "seasons", "content_types", "keywords")
    prof_before = req("GET", "/api/profile")
    try:
        saved = req("PUT", "/api/profile", {
            "target_roles": ["后端开发"], "tech_stack": ["Agent"], "companies": [],
            "seasons": [], "content_types": [], "keywords": [],
        })
        assert saved["is_empty"] is False and saved["matched_posts"] >= 1, saved
        match_only = req("GET", "/api/posts?matched_only=true&limit=100")
        assert match_only["total"] == saved["matched_posts"], (match_only["total"], saved["matched_posts"])
        assert all(x["match"]["matched"] and x["match"]["hits"] for x in match_only["items"])
        one = match_only["items"][0]
        assert req("GET", "/api/posts?limit=100")["items"][0].get("match") is not None
        detail = req("GET", "/api/posts/" + one["fingerprint"])
        assert detail["match"]["matched"] and detail["match"]["hits"]
        prof = req("GET", "/api/profile")
        assert prof["profile"]["target_roles"] == ["后端开发"]
        assert "suggestions" in prof and "favorites_count" in prof["suggestions"]
        assert {"target_roles", "tech_stack", "companies", "content_types", "seasons"} <= set(prof["options"])
    finally:
        req("PUT", "/api/profile", {k: prof_before["profile"].get(k, []) for k in prof_keys})

    # 简历版本管理 + 诊断全流程（结束后清理测试数据）
    r = req("POST", "/api/resumes", {
        "title": "冒烟测试简历", "target_role": "后端开发",
        "content": "实习经历\n- 参与后台系统日常需求开发与维护，协助团队完成迭代上线\n",
    })
    rid = r["id"]
    try:
        r2 = req("POST", f"/api/resumes/{rid}/versions", {
            "content": "实习经历\n- 引入 Redis + Lua 原子校验，128 线程压测下 P95 从 3.2s 降至 1.1s\n",
            "note": "补充量化指标",
        })
        assert r2["current_version"] == 2
        diff = req("GET", f"/api/resumes/{rid}/compare?v1=1&v2=2")
        assert diff["added"] > 0 and diff["deleted"] > 0
        r3 = req("POST", f"/api/resumes/{rid}/rollback", {"version": 1})
        assert r3["current_version"] == 3
        report = req("POST", "/api/diagnose", {"resume_id": rid, "version": 1, "target_role": "后端开发"})
        rules = {i["rule_id"] for i in report["issues"]}
        assert {"R01", "R02"}.issubset(rules), rules

        # 按风格生成：风格清单 + 生成（只读，不写库）+ 推荐风格 + 非法风格 400
        style_list = req("GET", "/api/resume-styles")
        sids = [s["id"] for s in style_list["styles"]]
        assert sids == ["backend-impact", "ai-app", "fresh-1page", "ats-plain"], sids
        assert all(s["example"] for s in style_list["styles"]), "每个风格都应给出素材库范例引用"
        draft = (
            "教育经历\n苏州大学 计算机技术 硕士 2023.09-2026.06\n"
            "实习经历\n- 我负责开发了 OCR 接口，然后引入 redis 缓存，P95 从 600ms 降到 200ms\n"
            "- 负责订单接口开发\n"
            "自我评价\n- 踏实肯干\n"
        )
        gen = req("POST", "/api/resumes/generate", {"content": draft, "style_id": "backend-impact"})
        assert "## 实习经历" in gen["markdown"] and "自我评价" not in gen["markdown"]
        assert gen["stats"]["dropped_sections"] == ["自我评价"]
        assert "我负责" not in gen["markdown"] and "Redis" in gen["markdown"]
        assert gen["changes"] and gen["pending"], (len(gen["changes"]), len(gen["pending"]))
        gen2 = req("POST", "/api/resumes/generate", {
            "resume_id": rid, "style_id": "ats-plain", "target_role": "后端开发",
        })
        assert gen2["recommended_style"] == "backend-impact", gen2["recommended_style"]
        assert req("GET", f"/api/resumes/{rid}")["current_version"] == r3["current_version"], "生成不应写库"

        # 简历 PDF 上传：文字层提取 → 原件取回 → 重复上传 409；另测「上传新建」后立即删除
        pdf_bytes = make_minimal_pdf(
            "Backend Resume: Redis cache P95 3.2s to 1.1s FastAPI Vue3 TypeScript LangGraph"
        )
        q = urllib.parse.urlencode({"filename": "smoke-resume.pdf"})
        up = req_raw("POST", f"/api/resumes/{rid}/versions/pdf?{q}", pdf_bytes, "application/pdf")
        ext = up["extracted"]
        assert ext["ocr_used"] is False and ext["pages"] == 1 and ext["chars"] > 20, ext
        v_new = up["resume"]["versions"][0]
        assert "Redis cache" in v_new["content"] and v_new["has_file"] is True, v_new
        ver_no = up["resume"]["current_version"]
        with urllib.request.urlopen(f"{BASE}/api/resumes/{rid}/versions/{ver_no}/file", timeout=15) as resp:
            assert resp.read() == pdf_bytes and "application/pdf" in resp.headers.get("Content-Type", "")
        try:
            req_raw("POST", f"/api/resumes/{rid}/versions/pdf?{q}", pdf_bytes, "application/pdf")
            raise AssertionError("重复上传同一 PDF 应返回 409")
        except urllib.error.HTTPError as exc:
            assert exc.code == 409, exc.code

        up_new = req_raw(
            "POST", "/api/resumes/upload?" + urllib.parse.urlencode({"filename": "smoke-new.pdf"}),
            pdf_bytes, "application/pdf",
        )
        assert up_new["resume"]["title"] == "smoke-new" and up_new["resume"]["versions"][0]["has_file"]
        req("DELETE", f"/api/resumes/{up_new['resume']['id']}")

        try:
            req("POST", "/api/resumes/generate", {"content": draft, "style_id": "nope"})
            raise AssertionError("未知风格应返回 400")
        except urllib.error.HTTPError as exc:
            assert exc.code == 400, exc.code

        # 投递追踪（只读检查：列表 / 统计 / 选项 / CSV 导出，不写入真实数据）
        apps = req("GET", "/api/applications")
        assert "items" in apps and "drafts" in apps
        app_stats = req("GET", "/api/applications/stats")
        assert len(app_stats["funnel"]) == 7 and "suggestions" in app_stats
        assert set(app_stats["totals"]) >= {"applications", "active", "offer", "drafts", "stale"}
        app_opts = req("GET", "/api/applications/options")
        assert len(app_opts["stages"]) == 7 and any(r["id"] == rid for r in app_opts["resumes"])
        csv_text = req("GET", "/api/applications/export.csv")
        assert isinstance(csv_text, str) and csv_text.lstrip("\ufeff").startswith("公司,岗位,渠道,投递日期")

        print("OK: health/stats/posts/snippets/frontend/profile/resume-versions/diff/rollback/diagnose/generate/applications 全部通过")
        print("诊断规则命中：", sorted(rules), "规则分：", report["score"])
        print("生成改写：", gen["stats"])
        print("投递概览：", {k: app_stats["totals"][k] for k in ("applications", "drafts", "offer")})
    finally:
        req("DELETE", f"/api/resumes/{rid}")


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        print("FAIL:", exc, file=sys.stderr)
        sys.exit(1)
