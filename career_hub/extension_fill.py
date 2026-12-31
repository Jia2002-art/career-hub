"""浏览器扩展（Manifest V3）智能填表规划：本地规则优先 + 可选大模型语义兜底。

设计原则：
- 规则能识别的标准字段 0 Token 瞬间给出值；
- 规则未命中的奇葩字段名（如北森 / Moka / 企业自建网申页）可选走一次 LLM JSON 映射；
- 严守防编造底线：提示词明确要求只能从用户已保存的个人资料取值，资料里没有的字段必须跳过不填。
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

from .autofill import choose_option, guess_field, option_match_score, resolve_values
from .llm_client import LLMClient, LLMError
from .llm_config import DEFAULT_CONFIG_PATH, load_config

LLM_MAP_PROMPT = """你是网申表单字段映射助手。下面给出用户的个人资料（user_profile）、用户的真实简历原文摘录（resume_excerpt，如有），以及网页上尚未匹配的表单字段列表（fields）。
请为每个能明确对应到用户资料或简历原文的字段，返回应该填写的值。

严格规则：
1. 只能基于 user_profile 或 resume_excerpt 里已有的真实信息映射、提炼或做格式转换（如日期 YYYY-MM / YYYY-MM-DD、学历/性别对应选项、实习/项目描述摘要）；
2. 严禁编造任何简历与资料中不存在的经历、公司、数字、成绩、家庭成员或期望薪资；对应不到就直接忽略该 idx；
3. 如果字段提供了 options 列表，返回的值必须从 options 里挑选最匹配的一项原文；
4. 若提供了 section_hint（用户框选区域的标题上下文），请优先按该区域语义匹配对应段落；
5. 只返回一个 JSON 对象：{"mappings": [{"idx": 0, "value": "...", "reason": "简短原因"}]}，不要输出多余解释。
"""


def extract_resume_sections(content: str) -> list[dict[str, Any]]:
    """把简历 Markdown/纯文本按章节拆成适合浮窗逐项点填的卡片结构。"""
    if not (content or "").strip():
        return []
    headings = (
        "教育背景", "教育经历", "实习经历", "实习经验", "工作经历", "项目经历", "项目经验",
        "专业技能", "技术栈", "技能清单", "学术成果", "科研成果", "获奖经历", "荣誉奖项", "自我评价", "其他",
    )
    sections: list[dict[str, Any]] = []
    cur_title = "个人概览"
    cur_lines: list[str] = []

    def flush() -> None:
        text = "\n".join(l for l in cur_lines if l.strip()).strip()
        if not text:
            return
        # 把较长章节按空行或 ### 子标题拆成多条，便于在浮窗里单条点填
        chunks: list[dict[str, str]] = []
        buf: list[str] = []
        sub_label = cur_title
        for line in cur_lines:
            s = line.strip()
            if not s:
                if buf:
                    chunks.append({"label": sub_label, "text": "\n".join(buf)})
                    buf = []
                continue
            if s.startswith("### "):
                if buf:
                    chunks.append({"label": sub_label, "text": "\n".join(buf)})
                    buf = []
                sub_label = s[4:].strip()[:28]
                buf.append(s[4:].strip())
            else:
                buf.append(s)
        if buf:
            chunks.append({"label": sub_label, "text": "\n".join(buf)})
        sections.append({"title": cur_title, "items": chunks[:6]})

    for raw in content.replace("\r\n", "\n").splitlines():
        s = raw.strip()
        hm = re.match(r"^#{1,2}\s+(.+?)\s*$", s)
        if hm:
            flush()
            cur_title = hm.group(1).strip()[:20]
            cur_lines = []
            continue
        clean_h = s.rstrip(":：")
        if 2 <= len(clean_h) <= 12 and any(clean_h == k for k in headings):
            flush()
            cur_title = clean_h
            cur_lines = []
            continue
        cur_lines.append(raw)
    flush()
    return sections[:8]


def _parse_llm_json(text: str) -> dict[str, Any]:
    raw = (text or "").strip()
    if not raw:
        return {}
    # 兼容 ```json ... ``` 围栏
    m = re.search(r"```(?:json)?\s*(\{.*?\})\s*```", raw, re.DOTALL)
    if m:
        raw = m.group(1)
    else:
        start = raw.find("{")
        end = raw.rfind("}")
        if start >= 0 and end > start:
            raw = raw[start:end + 1]
    try:
        data = json.loads(raw)
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def _compact_profile(values: dict[str, str]) -> dict[str, str]:
    """只把非空字段传给 LLM，避免噪声。"""
    return {k: v for k, v in values.items() if str(v or "").strip()}


def plan_field_values(
    controls: list[dict[str, Any]],
    profile: dict[str, Any],
    *,
    job: dict[str, Any] | None = None,
    use_llm: bool = True,
    resume_text: str = "",
    section_hint: str = "",
    llm_config_path: Path = DEFAULT_CONFIG_PATH,
    llm_client: Any = None,
) -> dict[str, Any]:
    """为前端扩展扫描到的表单控件生成填写计划。"""
    values = resolve_values(profile, job or {})
    custom_keys = tuple(k[7:] for k in values if k.startswith("custom:"))

    plans: list[dict[str, Any]] = []
    unmatched: list[dict[str, Any]] = []
    manual: list[str] = []
    manual_seen: set[str] = set()

    def add_manual(label: str) -> None:
        t = (label or "").strip()[:40]
        if t and t not in manual_seen and len(manual) < 25:
            manual_seen.add(t)
            manual.append(t)

    # 先按 radio 分组，其余逐个处理
    radio_groups: dict[str, list[dict[str, Any]]] = {}
    for c in controls:
        if c.get("kind") == "radio":
            gkey = str(c.get("name") or c.get("label") or c.get("idx"))
            radio_groups.setdefault(gkey, []).append(c)
    handled_radio: set[str] = set()

    for c in controls:
        kind = str(c.get("kind") or "text")
        idx = c.get("idx")
        label = str(c.get("label") or c.get("placeholder") or c.get("name") or c.get("id") or "").strip()
        if kind in ("checkbox", "file") or c.get("disabled"):
            if kind == "file":
                add_manual(label or "简历附件（请手动选择已导出的 PDF）")
            continue
        if c.get("readonly") and kind not in ("select", "custom_select"):
            add_manual(label)
            continue

        if kind == "radio":
            gkey = str(c.get("name") or c.get("label") or idx)
            if gkey in handled_radio:
                continue
            handled_radio.add(gkey)
            group = radio_groups.get(gkey, [c])
            glabel = str(group[0].get("label") or label)
            key = guess_field(
                glabel,
                placeholder=str(group[0].get("placeholder") or ""),
                aria=str(group[0].get("aria") or ""),
                name=str(group[0].get("name") or ""),
                el_id=str(group[0].get("id") or ""),
                custom_keys=custom_keys,
            )
            val = values.get(key, "") if key else ""
            if key and val:
                best_opt, best_score = None, 0
                for opt in group:
                    s = option_match_score(val, str(opt.get("option_text") or ""), str(opt.get("value") or ""))
                    if s > best_score:
                        best_opt, best_score = opt, s
                if best_opt is not None:
                    plans.append({
                        "idx": best_opt["idx"],
                        "kind": "radio",
                        "field": key,
                        "label": glabel,
                        "value": val,
                        "source": "rule",
                    })
                    continue
            add_manual(glabel)
            continue

        key = guess_field(
            str(c.get("label") or ""),
            placeholder=str(c.get("placeholder") or ""),
            aria=str(c.get("aria") or ""),
            name=str(c.get("name") or ""),
            el_id=str(c.get("id") or ""),
            autocomplete=str(c.get("autocomplete") or ""),
            custom_keys=custom_keys,
        )
        val = values.get(key, "") if key else ""
        if key and val:
            if kind == "select" and c.get("options"):
                chosen = choose_option(val, c["options"])
                if chosen:
                    val = str(chosen[1].get("text") or chosen[1].get("value") or val)
            plans.append({
                "idx": idx,
                "kind": kind,
                "field": key,
                "label": label,
                "value": val,
                "source": "rule",
            })
        elif label or c.get("placeholder") or c.get("name"):
            # 收集给 LLM 做一次语义兜底（限制最多 25 个）
            if len(unmatched) < 25:
                item: dict[str, Any] = {
                    "idx": idx,
                    "kind": kind,
                    "type": c.get("type", ""),
                    "label": str(c.get("label") or "")[:60],
                    "placeholder": str(c.get("placeholder") or "")[:60],
                    "name": str(c.get("name") or "")[:40],
                }
                if kind == "select" and c.get("options"):
                    item["options"] = [str(o.get("text") or "")[:40] for o in c["options"][:30] if o.get("text")]
                unmatched.append(item)
            else:
                add_manual(label)

    llm_used = False
    llm_error = ""
    compact = _compact_profile(values)
    if use_llm and unmatched and compact:
        client = llm_client
        if client is None:
            cfg = load_config(llm_config_path)
            if cfg.is_ready:
                client = LLMClient(cfg)
        if client is not None:
            llm_used = True
            unmatched_by_idx = {u["idx"]: u for u in unmatched}
            llm_payload: dict[str, Any] = {"user_profile": compact, "fields": unmatched}
            if (resume_text or "").strip():
                llm_payload["resume_excerpt"] = resume_text.strip()[:3500]
            if (section_hint or "").strip():
                llm_payload["section_hint"] = section_hint.strip()[:300]
            user_msg = json.dumps(llm_payload, ensure_ascii=False)
            try:
                resp = client.chat(
                    [
                        {"role": "system", "content": LLM_MAP_PROMPT},
                        {"role": "user", "content": user_msg},
                    ],
                    tools=[],
                )
                parsed = _parse_llm_json(resp.get("content") or "")
                mapped_ids: set[Any] = set()
                for m in (parsed.get("mappings") or []):
                    if not isinstance(m, dict):
                        continue
                    mid = m.get("idx")
                    mval = str(m.get("value") or "").strip()
                    if mid in unmatched_by_idx and mval and mid not in mapped_ids:
                        u = unmatched_by_idx[mid]
                        mapped_ids.add(mid)
                        plans.append({
                            "idx": mid,
                            "kind": u["kind"],
                            "field": "llm",
                            "label": u["label"] or u["placeholder"] or u["name"],
                            "value": mval,
                            "source": "llm",
                        })
                for u in unmatched:
                    if u["idx"] not in mapped_ids:
                        add_manual(u["label"] or u["placeholder"] or u["name"])
            except (LLMError, Exception) as exc:  # noqa: BLE001
                llm_error = str(exc)[:160]
                for u in unmatched:
                    add_manual(u["label"] or u["placeholder"] or u["name"])
        else:
            for u in unmatched:
                add_manual(u["label"] or u["placeholder"] or u["name"])
    else:
        for u in unmatched:
            add_manual(u["label"] or u["placeholder"] or u["name"])

    return {
        "plans": plans,
        "manual": manual,
        "llm_used": llm_used,
        "llm_error": llm_error,
        "rule_count": sum(1 for p in plans if p["source"] == "rule"),
        "llm_count": sum(1 for p in plans if p["source"] == "llm"),
    }


_JAH_DATE_RE = re.compile(
    r"(20\d{2})[./-](\d{1,2})\s*(?:--|—|–|-|~|至)\s*(?:(20\d{2})[./-](\d{1,2})|(至今|Present|Now))",
    re.IGNORECASE,
)


def _split_dates(text: str) -> tuple[str, str, str]:
    m = _JAH_DATE_RE.search(text)
    if not m:
        return "", "", text.strip()
    s_date = f"{m.group(1)}-{int(m.group(2)):02d}"
    e_date = f"{m.group(3)}-{int(m.group(4)):02d}" if m.group(3) else "至今"
    rest = (text[:m.start()] + " " + text[m.end():]).strip()
    return s_date, e_date, rest


def build_jah_sync_payload(
    profile: dict[str, Any],
    *,
    resume_content: str = "",
    resume_pdf_base64: str = "",
    resume_file_name: str = "",
    id_card_images: dict[str, dict[str, str]] | None = None,
) -> dict[str, Any]:
    """将 Career Hub 的个人资料、当前简历与最新 PDF 转换为 Job-Application-Helper 的 UserProfile 结构。"""
    p = profile or {}
    personal = {
        "name": str(p.get("name") or "").strip(),
        "gender": str(p.get("gender") or "").strip(),
        "birthDate": str(p.get("birthday") or "").strip(),
        "phone": str(p.get("phone") or "").strip(),
        "email": str(p.get("email") or "").strip(),
        "wechat": str(p.get("wechat") or "").strip(),
        "idCard": str(p.get("id_card") or "").strip(),
        "politicalStatus": str(p.get("political_status") or "").strip(),
        "ethnicity": str(p.get("ethnicity") or "").strip(),
        "hometown": str(p.get("hometown") or "").strip(),
        "currentAddress": str(p.get("current_city") or p.get("target_city") or "").strip(),
        "selfEvaluation": str(p.get("self_evaluation") or "").strip(),
        "hobbies": str(p.get("hobbies") or "").strip(),
        "extraFields": dict(p.get("basic_extra_fields") or {}),
    }

    sections = extract_resume_sections(resume_content)
    parsed_edu: list[dict[str, Any]] = []
    parsed_exp: list[dict[str, Any]] = []
    parsed_proj: list[dict[str, Any]] = []
    parsed_skills: list[str] = []

    for sec in sections:
        stitle = sec["title"]
        if any(k in stitle for k in ("教育", "学历")):
            for idx, it in enumerate(sec["items"]):
                first_line = (it["text"].splitlines()[0] if it["text"] else "").replace("**", "").strip()
                sd, ed, rest = _split_dates(first_line)
                parts = [x for x in re.split(r"[\s|｜/]+", rest) if x]
                school = parts[0] if parts else str(p.get("school") or "")
                degree = next((x for x in parts if x in ("博士", "硕士", "本科", "大专", "研究生")), str(p.get("degree") or ""))
                major_parts = [x for x in parts[1:] if x != degree]
                major = " ".join(major_parts) or str(p.get("major") or "")
                if school:
                    parsed_edu.append({
                        "id": f"ch-edu-{idx + 1}",
                        "school": school,
                        "college": "",
                        "major": major,
                        "degree": degree,
                        "startDate": sd,
                        "endDate": ed,
                        "educationType": "统招全日制",
                    })
        elif any(k in stitle for k in ("实习", "工作")):
            for idx, it in enumerate(sec["items"]):
                lines = [l.strip() for l in it["text"].splitlines() if l.strip()]
                if not lines:
                    continue
                head = lines[0].replace("**", "")
                sd, ed, rest = _split_dates(head)
                parts = [x for x in re.split(r"[\s|｜]+", rest) if x]
                company = parts[0] if parts else it["label"]
                position = " ".join(parts[1:]) if len(parts) > 1 else ""
                desc = "\n".join(lines[1:]).strip() or head
                parsed_exp.append({
                    "id": f"ch-exp-{idx + 1}",
                    "company": company[:60],
                    "position": position[:60],
                    "startDate": sd,
                    "endDate": ed,
                    "description": desc,
                })
        elif "项目" in stitle:
            for idx, it in enumerate(sec["items"]):
                lines = [l.strip() for l in it["text"].splitlines() if l.strip()]
                if not lines:
                    continue
                head = lines[0].replace("**", "")
                sd, ed, rest = _split_dates(head)
                desc = "\n".join(lines[1:]).strip() or head
                parsed_proj.append({
                    "id": f"ch-proj-{idx + 1}",
                    "name": (rest or it["label"])[:80],
                    "role": "",
                    "startDate": sd,
                    "endDate": ed,
                    "description": desc,
                })
        elif any(k in stitle for k in ("技术", "技能")):
            for it in sec["items"]:
                for line in it["text"].splitlines():
                    cleaned = re.sub(r"^[-*•·\s]+", "", line).strip()
                    if cleaned and cleaned not in parsed_skills:
                        parsed_skills.append(cleaned[:120])

    # 优先使用用户在 Career Hub 资料库中维护的结构化数组，为空时回退简历解析结果
    education = list(p.get("education") or []) or parsed_edu
    experience = list(p.get("experience") or []) or parsed_exp
    projects = list(p.get("projects") or []) or parsed_proj
    skills = list(p.get("skills") or []) or parsed_skills
    awards = list(p.get("awards") or [])
    certifications = list(p.get("certifications") or [])

    # 如果简历正文未解析出教育经历，用填表资料兜底一条
    if not education and str(p.get("school") or "").strip():
        education.append({
            "id": "ch-edu-1",
            "school": str(p.get("school") or "").strip(),
            "major": str(p.get("major") or "").strip(),
            "degree": str(p.get("degree") or "").strip(),
            "startDate": "",
            "endDate": str(p.get("graduation_year") or "").strip(),
            "educationType": "统招全日制",
        })

    custom_info: list[dict[str, str]] = []
    for ck, cv in (p.get("basic_extra_fields") or {}).items():
        if str(ck).strip() and str(cv).strip():
            custom_info.append({"id": f"ch-be-{len(custom_info) + 1}", "name": str(ck).strip(), "content": str(cv).strip()})
    for ck, cv in (p.get("custom_fields") or {}).items():
        if str(ck).strip() and str(cv).strip():
            custom_info.append({"id": f"ch-cf-{len(custom_info) + 1}", "name": str(ck).strip(), "content": str(cv).strip()})
    for extra_k, extra_lbl in (("target_city", "意向城市"), ("target_position", "意向岗位"), ("referral_code", "内推码"), ("github", "GitHub")):
        val = str(p.get(extra_k) or "").strip()
        if val:
            custom_info.append({"id": f"ch-ex-{extra_k}", "name": extra_lbl, "content": val})

    out: dict[str, Any] = {
        "personal": personal,
        "education": education,
        "experience": experience,
        "projects": projects,
        "awards": awards,
        "customSections": list(p.get("custom_sections") or []),
        "customInformation": custom_info,
        "skills": skills[:30],
        "certifications": certifications,
    }
    if resume_pdf_base64 and resume_file_name:
        from datetime import datetime
        out["resume"] = {
            "fileName": resume_file_name,
            "fileData": f"data:application/pdf;base64,{resume_pdf_base64}",
            "fileType": "application/pdf",
            "parsedText": (resume_content or "")[:8000],
            "uploadDate": datetime.now().isoformat(timespec="seconds"),
        }
    if id_card_images:
        out["idCardImages"] = id_card_images
    return out
