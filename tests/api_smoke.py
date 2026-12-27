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
        try:
            req("POST", "/api/resumes/generate", {"content": draft, "style_id": "nope"})
            raise AssertionError("未知风格应返回 400")
        except urllib.error.HTTPError as exc:
            assert exc.code == 400, exc.code
        print("OK: health/stats/posts/snippets/frontend/resume-versions/diff/rollback/diagnose/generate 全部通过")
        print("诊断规则命中：", sorted(rules), "规则分：", report["score"])
        print("生成改写：", gen["stats"])
    finally:
        req("DELETE", f"/api/resumes/{rid}")


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        print("FAIL:", exc, file=sys.stderr)
        sys.exit(1)
