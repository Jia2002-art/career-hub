"""简历 PDF 生成器：默认使用 ZJU XeLaTeX 模板（D:\\project\\resume\\zju-resume-template），
缺少 XeLaTeX 时自动回退到本机 Edge 无头打印（同款 ZJU 蓝白 A4 版式）。

特性：
- 编译全程在临时目录进行，绝不改动模板目录内任何文件
- Markdown / 纯文本简历自动转结构化 ZJU LaTeX（含安全转义、加粗、日期右对齐、FontAwesome 图标）
- 可选自动带上模板目录中的证件照（照片简历低画质.jpg / avatar.jpg）
"""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import tempfile
from pathlib import Path
from typing import Any

DEFAULT_TEMPLATE_DIR = Path(
    os.environ.get("CAREER_HUB_RESUME_TEMPLATE_DIR", r"D:\project\resume\zju-resume-template")
)

SECTION_ICON_MAP: list[tuple[tuple[str, ...], str]] = [
    (("教育", "学历", "education"), r"\faGraduationCap"),
    (("实习", "工作", "internship", "experience"), r"\faBriefcase"),
    (("项目", "project"), r"\faUsers"),
    (("技能", "技术栈", "专业技能", "skill"), r"\faCogs"),
    (("学术", "论文", "科研", "成果", "publication"), r"\faList"),
    (("荣誉", "获奖", "奖项", "award"), r"\faTrophy"),
    (("其他", "自我评价", "证书", "other"), r"\faInfo"),
]

SECTION_HEADING_KEYWORDS = (
    "教育背景", "教育经历", "实习经历", "实习经验", "工作经历", "项目经历", "项目经验",
    "专业技能", "技术栈", "技能清单", "学术成果", "科研成果", "论文发表",
    "获奖经历", "荣誉奖项", "校园经历", "自我评价", "其他",
)

DATE_RANGE_RE = re.compile(
    r"(20\d{2}[./-]\d{1,2}\s*(?:--|—|–|-|~|至)\s*(?:20\d{2}[./-]\d{1,2}|至今|Present|Now))\s*$",
    re.IGNORECASE,
)
BULLET_RE = re.compile(r"^\s*(?:[-*•·]|\d+[.、)])\s+(.*)$")
MD_HEADING_RE = re.compile(r"^(#{1,3})\s+(.+?)\s*$")
PHONE_RE = re.compile(r"1[3-9]\d[\s-]?\d{4}[\s-]?\d{4}")
EMAIL_RE = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")
URL_RE = re.compile(r"https?://[^\s,，）)]+")


class PdfExportError(RuntimeError):
    """PDF 生成失败。"""


def _escape_latex(text: str) -> str:
    """安全转义 LaTeX 特殊字符（不含已生成的命令）。"""
    repl = {
        "\\": r"\textbackslash{}",
        "&": r"\&",
        "%": r"\%",
        "$": r"\$",
        "#": r"\#",
        "_": r"\_",
        "{": r"\{",
        "}": r"\}",
        "~": r"\textasciitilde{}",
        "^": r"\textasciicircum{}",
    }
    return "".join(repl.get(ch, ch) for ch in text)


def _format_inline(text: str) -> str:
    """将行内 Markdown（**加粗**、`行内代码`、[文字](url)）转为安全 LaTeX。"""
    tokens: list[str] = []
    # 按顺序切分 **bold**、 `code`、 [label](url)
    pattern = re.compile(r"(\*\*[^*]+\*\*|`[^`]+`|\[[^\]]+\]\(https?://[^)]+\))")
    pos = 0
    for m in pattern.finditer(text):
        if m.start() > pos:
            tokens.append(_escape_latex(text[pos:m.start()]))
        raw = m.group(0)
        if raw.startswith("**") and raw.endswith("**"):
            tokens.append(r"\textbf{" + _escape_latex(raw[2:-2]) + "}")
        elif raw.startswith("`") and raw.endswith("`"):
            tokens.append(r"\texttt{" + _escape_latex(raw[1:-1]) + "}")
        else:
            lm = re.match(r"^\[([^\]]+)\]\((https?://[^)]+)\)$", raw)
            if lm:
                tokens.append(r"\href{" + lm.group(2) + "}{" + _escape_latex(lm.group(1)) + "}")
            else:
                tokens.append(_escape_latex(raw))
        pos = m.end()
    if pos < len(text):
        tokens.append(_escape_latex(text[pos:]))
    return "".join(tokens)


def _icon_for_section(title: str) -> str:
    low = title.lower()
    for keys, icon in SECTION_ICON_MAP:
        if any(k in low for k in keys):
            return icon
    return r"\faInfo"


def _is_plain_section_title(line: str) -> bool:
    clean = line.strip().rstrip(":：")
    if not clean or len(clean) > 16:
        return False
    return any(clean == kw or clean.startswith(kw) for kw in SECTION_HEADING_KEYWORDS)


def _parse_resume_markdown(
    content: str,
    title: str = "",
    target_role: str = "",
    profile: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """把 Markdown/纯文本简历解析为 {header, sections} 结构。"""
    prof = profile or {}
    lines = (content or "").replace("\r\n", "\n").splitlines()

    header_lines: list[str] = []
    sections: list[dict[str, Any]] = []
    current_sec: dict[str, Any] | None = None

    for raw in lines:
        s = raw.strip()
        if not s:
            if current_sec is not None:
                current_sec["lines"].append("")
            continue

        hm = MD_HEADING_RE.match(s)
        if hm:
            level = len(hm.group(1))
            htext = hm.group(2).strip()
            if level == 1 and current_sec is None and not header_lines:
                header_lines.append(htext)
                continue
            if level <= 2:
                current_sec = {"title": htext, "lines": []}
                sections.append(current_sec)
                continue
            # ### 作为项目/经历子标题保留
            if current_sec is None:
                current_sec = {"title": "个人经历", "lines": []}
                sections.append(current_sec)
            current_sec["lines"].append(f"### {htext}")
            continue

        if _is_plain_section_title(s):
            current_sec = {"title": s.rstrip(":："), "lines": []}
            sections.append(current_sec)
            continue

        if current_sec is None:
            header_lines.append(s)
        else:
            current_sec["lines"].append(s)

    # 提取抬头信息
    header_blob = "\n".join(header_lines)
    name = ""
    role = target_role.strip()
    phone = ""
    email = ""
    github = ""
    extra_meta: list[str] = []

    if header_lines:
        first = re.sub(r"^(?:姓名[:：]\s*)", "", header_lines[0]).strip()
        if len(first) <= 20 and not PHONE_RE.search(first) and not EMAIL_RE.search(first):
            name = first
    if not name:
        name = str(prof.get("name") or "").strip() or (title.strip()[:20] if title.strip() else "个人简历")

    pm = PHONE_RE.search(header_blob)
    phone = pm.group(0) if pm else str(prof.get("phone") or "").strip()
    em = EMAIL_RE.search(header_blob)
    email = em.group(0) if em else str(prof.get("email") or "").strip()
    um = URL_RE.search(header_blob)
    github = um.group(0) if um else str(prof.get("github") or "").strip()

    for hl in header_lines:
        rm = re.search(r"(?:求职意向|实习意向|意向岗位|目标岗位)[:：]\s*([^|｜\n]+)", hl)
        if rm and not role:
            role = rm.group(1).strip()
    if not role:
        role = str(prof.get("target_position") or "").strip()

    for m_age in re.findall(r"\d{2}\s*岁", header_blob):
        extra_meta.append(m_age.replace(" ", ""))
    if "男" in header_blob and "女" not in header_blob:
        extra_meta.append("男")
    elif "女" in header_blob and "男" not in header_blob:
        extra_meta.append("女")
    elif prof.get("gender"):
        extra_meta.append(str(prof["gender"]))

    return {
        "header": {
            "name": name,
            "role": role,
            "phone": phone,
            "email": email,
            "github": github,
            "extra": extra_meta[:2],
        },
        "sections": sections,
    }


def _render_section_body(lines: list[str]) -> str:
    """将章节正文行渲染为 ZJU 模板风格 LaTeX。"""
    out: list[str] = []
    in_list = False

    def close_list() -> None:
        nonlocal in_list
        if in_list:
            out.append(r"\end{itemize}")
            in_list = False

    for raw in lines:
        s = raw.strip()
        if not s:
            close_list()
            continue

        bm = BULLET_RE.match(s)
        if bm:
            if not in_list:
                out.append(r"\begin{itemize}[nosep, topsep=\intraProjectListTopSep]")
                in_list = True
            item_text = bm.group(1).strip()
            # 识别「小标题：正文」自动加粗小标题（匹配 CV.tex 风格）
            lead = re.match(r"^([^：:\*]{2,18})([：:])\s*(.+)$", item_text)
            if lead and not item_text.startswith("**"):
                formatted = (
                    r"\textbf{" + _escape_latex(lead.group(1)) + "}"
                    + _escape_latex(lead.group(2)) + " "
                    + _format_inline(lead.group(3))
                )
            else:
                formatted = _format_inline(item_text)
            out.append(f"    \\item {formatted}")
            continue

        close_list()

        # 子标题（### 开头或带末尾日期区间）
        is_sub = s.startswith("### ")
        body = s[4:].strip() if is_sub else s
        dm = DATE_RANGE_RE.search(body)
        if dm:
            date_str = dm.group(1).strip()
            left = body[:dm.start()].strip().rstrip("|｜·- ")
            left_tex = _format_inline(left) if "**" in left else (r"\textbf{" + _escape_latex(left) + "}")
            out.append(rf"\projectsep {left_tex} \hfill {_escape_latex(date_str)} \titlebreak")
        elif is_sub:
            left_tex = _format_inline(body) if "**" in body else (r"\textbf{" + _escape_latex(body) + "}")
            out.append(rf"\projectsep {left_tex} \titlebreak")
        else:
            out.append(_format_inline(body) + "\n")

    close_list()
    return "\n".join(out)


def markdown_to_zju_tex(
    content: str,
    *,
    title: str = "",
    target_role: str = "",
    profile: dict[str, Any] | None = None,
    template_dir: Path = DEFAULT_TEMPLATE_DIR,
    include_photo: bool = True,
) -> str:
    """将 Markdown/纯文本简历渲染为完整的 ZJU XeLaTeX 源码。"""
    parsed = _parse_resume_markdown(content, title=title, target_role=target_role, profile=profile)
    h = parsed["header"]

    main_font_dir = (template_dir / "fonts" / "Main").as_posix().rstrip("/") + "/"
    cjk_font_dir = (template_dir / "fonts" / "hansans").as_posix().rstrip("/") + "/"

    # 查找证件照
    photo_block = ""
    if include_photo:
        for fname in ("照片简历低画质.jpg", "avatar.jpg", "证件照.jpg"):
            p = template_dir / fname
            if p.is_file():
                photo_posix = p.as_posix()
                photo_block = (
                    "\\begin{tikzpicture}[remember picture, overlay]\n"
                    f"    \\node[anchor = north east] at ($(current page.north east)+(-1cm,-1.2cm)$) "
                    f"{{\\includegraphics[height=2.5cm]{{{photo_posix}}}}};\n"
                    "\\end{tikzpicture}%\n"
                )
                break

    # 抬头居中表格（与 CV.tex 一致）
    header_rows = [rf"\LARGE\bfseries{{{_escape_latex(h['name'])}}} \\"]
    if h["role"]:
        header_rows.append(
            rf"\normalsize\makebox[0pt][r]{{求职意向}}\hspace{{0.12em}}:\hspace{{0.12em}}"
            rf"\makebox[0pt][l]{{{_escape_latex(h['role'])}}} \\"
        )
    if h["phone"] or h["email"]:
        left_p = rf"\faPhone\ {_escape_latex(h['phone'])}" if h["phone"] else ""
        right_e = (
            rf"\faEnvelopeO\ \href{{mailto:{h['email']}}}{{{_escape_latex(h['email'])}}}"
            if h["email"] else ""
        )
        if left_p and right_e:
            header_rows.append(
                rf"\normalsize\makebox[0pt][r]{{{left_p}}}\hspace{{0.12em}}|\hspace{{0.12em}}"
                rf"\makebox[0pt][l]{{{right_e}}} \\"
            )
        else:
            header_rows.append(rf"\normalsize{{{left_p or right_e}}} \\")
    if h["extra"]:
        if len(h["extra"]) >= 2:
            header_rows.append(
                rf"\normalsize\makebox[0pt][r]{{{_escape_latex(h['extra'][0])}}}\hspace{{0.12em}}|\hspace{{0.12em}}"
                rf"\makebox[0pt][l]{{{_escape_latex(h['extra'][1])}}}"
            )
        else:
            header_rows.append(rf"\normalsize{{{_escape_latex(h['extra'][0])}}}")
    if h["github"]:
        header_rows.append(
            rf"\\ \normalsize{{\faGithubSquare\ \href{{{h['github']}}}{{{_escape_latex(h['github'])}}}}}"
        )

    sec_blocks: list[str] = []
    for sec in parsed["sections"]:
        icon = _icon_for_section(sec["title"])
        sec_title = _escape_latex(sec["title"])
        body = _render_section_body(sec["lines"])
        sec_blocks.append(
            rf"\section{{\makebox[\widthof{{{icon}}}][c]{{\color{{CVBlue}}{icon}}}\ {sec_title}}}"
            + "\n"
            + body
        )

    # 字体配置：优先使用模板目录字体，不存在时退回系统字体
    has_main_fonts = (template_dir / "fonts" / "Main" / "texgyretermes-regular.otf").is_file()
    has_cjk_fonts = (template_dir / "fonts" / "hansans" / "NotoSansSC-Regular.ttf").is_file()
    main_font_cfg = (
        f"\\setmainfont[\n    Path = {main_font_dir},\n    Extension = .otf,\n"
        f"    BoldFont = texgyretermes-bold.otf,\n]{{texgyretermes-regular.otf}}"
        if has_main_fonts else ""
    )
    cjk_font_cfg = (
        f"\\setCJKmainfont[\n    Path = {cjk_font_dir},\n    Extension = .ttf,\n"
        f"    BoldFont = NotoSansSC-Bold.ttf,\n]{{NotoSansSC-Regular.ttf}}"
        if has_cjk_fonts else r"\setCJKmainfont{Microsoft YaHei}"
    )

    return rf"""\documentclass[10pt]{{article}}
\setlength{{\parindent}}{{0pt}}
\usepackage{{xltxtra}}
\usepackage{{hyperref}}
\hypersetup{{hidelinks}}
\usepackage{{url}}
\urlstyle{{tt}}
\usepackage{{xcolor}}
\definecolor{{CVBlue}}{{RGB}}{{23,110,191}}
\usepackage{{calc}}
\usepackage{{graphicx}}
\usepackage{{tikz}}
\usetikzlibrary{{calc}}
\usepackage{{fontspec}}
\usepackage{{xeCJK}}
\usepackage{{enumitem}}
\CJKsetecglue{{}}

{main_font_cfg}
{cjk_font_cfg}

\usepackage{{relsize}}
\usepackage{{xspace}}
\usepackage{{fontawesome}}

\usepackage[
    a4paper,
    left=1cm,
    right=1cm,
    top=1.2cm,
    bottom=0.8cm,
    nohead
]{{geometry}}

\renewcommand{{\baselinestretch}}{{1.15}}

\usepackage{{titlesec}}
\setlist{{noitemsep}}
\setlist[itemize]{{topsep=0.25em, leftmargin=*}}
\setlist[enumerate]{{topsep=0.25em, leftmargin=*}}

\newlength{{\interProjectSpacing}}
\setlength{{\interProjectSpacing}}{{0.55em}}
\newcommand{{\projectsep}}{{\vspace{{\interProjectSpacing}}}}
\newlength{{\intraProjectTitleSep}}
\setlength{{\intraProjectTitleSep}}{{0.35em}}
\newcommand{{\titlebreak}}{{\\[\intraProjectTitleSep]}}
\newlength{{\intraProjectListTopSep}}
\setlength{{\intraProjectListTopSep}}{{0.2em}}

\titleformat{{\section}}
{{\large\bfseries\raggedright}}
{{}}{{0em}}
{{}}
[{{\color{{CVBlue}}\titlerule}}]
\titlespacing*{{\section}}{{0cm}}{{*0.95}}{{*0.55}}

\begin{{document}}
\pagenumbering{{gobble}}
{photo_block}\centerline{{\begin{{tabular}}{{@{{}}c@{{}}}}
{chr(10).join(header_rows)}
\end{{tabular}}}}

{chr(10).join(sec_blocks)}
\end{{document}}
"""


def _find_xelatex() -> str | None:
    found = shutil.which("xelatex")
    if found:
        return found
    for candidate in (
        r"D:\texlive\2026\bin\windows\xelatex.exe",
        r"C:\texlive\2026\bin\windows\xelatex.exe",
        r"C:\texlive\2025\bin\windows\xelatex.exe",
    ):
        if Path(candidate).is_file():
            return candidate
    return None


def _find_edge() -> str | None:
    for candidate in (
        r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
        r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
        shutil.which("msedge") or "",
    ):
        if candidate and Path(candidate).is_file():
            return candidate
    return None


def _compile_xelatex(tex_source: str, timeout: int = 60) -> bytes:
    xelatex = _find_xelatex()
    if not xelatex:
        raise PdfExportError("未找到 xelatex")
    with tempfile.TemporaryDirectory(prefix="career_hub_pdf_") as tmp:
        work = Path(tmp)
        tex_path = work / "resume.tex"
        tex_path.write_text(tex_source, encoding="utf-8")
        # 跑两遍以稳定 tikz overlay 证件照坐标
        for _ in range(2):
            proc = subprocess.run(
                [xelatex, "-interaction=nonstopmode", "-halt-on-error", "resume.tex"],
                cwd=str(work),
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                timeout=timeout,
            )
            if proc.returncode != 0:
                log_tail = (proc.stdout or b"").decode("utf-8", errors="ignore")[-900:]
                raise PdfExportError(f"XeLaTeX 编译失败：{log_tail}")
        pdf_path = work / "resume.pdf"
        if not pdf_path.is_file():
            raise PdfExportError("XeLaTeX 未生成 PDF 文件")
        return pdf_path.read_bytes()


def _compile_edge_fallback(content: str, title: str = "", target_role: str = "") -> bytes:
    edge = _find_edge()
    if not edge:
        raise PdfExportError("未检测到 XeLaTeX 或 Edge，无法生成 PDF")
    from .richtext import markdown_to_html

    body_html = markdown_to_html(content)
    html = f"""<!doctype html><html lang="zh-CN"><head><meta charset="utf-8">
<style>
@page {{ size: A4; margin: 12mm 11mm 10mm 11mm; }}
body {{ font-family: "Noto Sans SC", "Microsoft YaHei", sans-serif; font-size: 10pt; line-height: 1.45; color: #111; margin: 0; }}
h1 {{ text-align: center; font-size: 18pt; margin: 0 0 4pt; }}
h2 {{ font-size: 12pt; color: #176ebf; border-bottom: 1.2pt solid #176ebf; padding-bottom: 2pt; margin: 10pt 0 5pt; }}
h3 {{ font-size: 10.5pt; margin: 6pt 0 2pt; }}
p {{ margin: 3pt 0; }}
ul {{ margin: 2pt 0 5pt; padding-left: 16pt; }}
li {{ margin: 1.5pt 0; }}
</style></head><body>{body_html}</body></html>"""
    with tempfile.TemporaryDirectory(prefix="career_hub_edge_pdf_") as tmp:
        work = Path(tmp)
        html_path = work / "resume.html"
        pdf_path = work / "resume.pdf"
        html_path.write_text(html, encoding="utf-8")
        proc = subprocess.run(
            [edge, "--headless=new", "--disable-gpu", f"--print-to-pdf={pdf_path}", "--no-pdf-header-footer", html_path.as_uri()],
            stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=30,
        )
        if proc.returncode != 0 or not pdf_path.is_file():
            raise PdfExportError("Edge 无头打印 PDF 失败")
        return pdf_path.read_bytes()


def render_resume_pdf(
    content: str,
    *,
    title: str = "",
    target_role: str = "",
    profile: dict[str, Any] | None = None,
    template_dir: Path | None = None,
    include_photo: bool = True,
) -> dict[str, Any]:
    """生成简历 PDF，优先使用 ZJU XeLaTeX 模板，不可用时自动降级到 Edge 打印。"""
    if not (content or "").strip():
        raise PdfExportError("简历正文为空，无法生成 PDF")
    tpl = Path(template_dir) if template_dir else DEFAULT_TEMPLATE_DIR
    tex = markdown_to_zju_tex(
        content, title=title, target_role=target_role,
        profile=profile, template_dir=tpl, include_photo=include_photo,
    )
    engine = "xelatex-zju"
    try:
        pdf_bytes = _compile_xelatex(tex)
    except PdfExportError:
        if _find_edge():
            pdf_bytes = _compile_edge_fallback(content, title=title, target_role=target_role)
            engine = "edge-zju-fallback"
        else:
            raise

    pages = 1
    try:
        import pymupdf as fitz  # type: ignore
        doc = fitz.open(stream=pdf_bytes, filetype="pdf")
        pages = len(doc)
        doc.close()
    except Exception:
        pass

    return {
        "pdf_bytes": pdf_bytes,
        "size": len(pdf_bytes),
        "pages": pages,
        "engine": engine,
        "tex": tex,
    }
