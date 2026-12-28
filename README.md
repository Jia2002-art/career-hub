# career-hub · 计算机实习 / 秋招帖子分类与简历素材库

![Python](https://img.shields.io/badge/Python-3.10%2B-3458df?style=flat-square&logo=python&logoColor=white)
![FastAPI](https://img.shields.io/badge/FastAPI-0.110%2B-009688?style=flat-square&logo=fastapi&logoColor=white)
![Vue 3](https://img.shields.io/badge/Vue%203-TypeScript-42b883?style=flat-square&logo=vue.js&logoColor=white)
![SQLite](https://img.shields.io/badge/SQLite-local--first-003b57?style=flat-square&logo=sqlite&logoColor=white)
![MCP](https://img.shields.io/badge/MCP-22%20tools-53647d?style=flat-square)

把小红书等平台上公开的计算机实习、秋招面经与简历经验帖，整理成**可检索的分类索引**、**可复用的实习 / 项目描述参考**，并提供**带版本管理的简历工作台、规则诊断与按风格生成**；再加上**投递追踪**（截屏识别进度）、**职位推荐**（多源汇总与半自动投递）和**带人工确认的 AI 对话助手**。核心管道零第三方依赖；Web 界面为 FastAPI + Vue3/TS，数据全部落在本机 SQLite。

![帖子库：分类索引、匹配度徽章与卡片流](docs/screenshots/posts.png)

> **合规边界**：仅用于个人学习与求职准备。只处理你自己浏览到的公开内容，不批量抓取、不商用、不传播他人隐私；引用请注明原作者与原文链接。

## 界面预览

截图用仓库自带样例数据 + 虚构人物生成（示例大学 / 林一舟 / 138-0000-0000 / demo@example.com），不代表任何真实简历或投递记录。

| 投递追踪：截屏识别草稿 · 漏斗 · 调整建议 | 投递时间线：邀约（待参加）与阶段事件 |
| --- | --- |
| ![投递追踪](docs/screenshots/apps.png) | ![投递时间线](docs/screenshots/apps-timeline.png) |

| 简历诊断：规则编号、原文证据与范例 | 按风格生成：逐条改写对照与待补清单 |
| --- | --- |
| ![简历诊断](docs/screenshots/diagnose.png) | ![按风格生成](docs/screenshots/generate.png) |

| 简历版本：每次保存 / 回滚都生成新版本 | AI 对话：复用工具层，写操作先预览再确认 |
| --- | --- |
| ![简历版本](docs/screenshots/resumes.png) | ![AI 对话](docs/screenshots/chat.png) |

职位推荐页（多源汇总、三层去重与公司屏蔽）见下方「职位推荐」一节。

## 整体结构

![整体结构](docs/architecture.png)

- **输入 → 处理 → 存储 → 出口**：帖子、简历版本、投递事件、职位与对话各自落表（`data/*.db`，不入库）；Web、CLI、MCP 与 AI 对话共用同一套底层能力。
- **确定性逻辑留在代码里**：去重、限频、简历版本只增不改、诊断与改写规则、写操作两步确认都由代码兜底；模型只出现在对话层，做意图理解与措辞。

## 背景：采集入口的两条路

- **牛客（已接入）**：公开面经接口无需登录态，匿名可获取搜索结果、讨论帖与动态帖的完整正文、作者、发布时间、点赞数。见 `career_hub/nowcoder.py`，低频增量采集。
- **小红书（可插拔导入）**：原计划复用 `NanmiCoder/MediaCrawler`，但该仓库已因平台合规通知**永久停更并删除全部源码**，作者明确反对另建公开仓库或公开 Fork 传播。因此小红书侧不内置爬虫，改为导入浏览器手工整理、收藏导出或第三方工具的导出文件（JSON/CSV/MD/TXT/HTML），进入同一条分类管道。

## 快速开始

```bash
cd career-hub
pip install -r requirements.txt         # Web 模式需要 fastapi / uvicorn；上传简历 PDF 需要 pymupdf
python run.py web                       # 一键启动本地 Web + 自动开浏览器 + 全局快捷键 Ctrl+Alt+J（可用 --no-open / --no-hotkey / --tray）
python run.py tray                      # 启动本地 Web + Windows 系统托盘常驻 + 全局快捷键（或直接双击 Start-Career-Hub.vbs 无黑框启动）
python run.py desktop                   # 本机桌面窗口（可选 pywebview，未装降级浏览器）
python run.py mcp                       # 启动 MCP stdio 工具层（供 Agent 调用，零依赖）
python run.py nowcoder                  # 牛客匿名采面经（小批量：8 篇详情 / 16 次请求封顶 / 间隔 2s）
python run.py nowcoder --query "字节 后端 面经" --max-details 6 --delay 2.0
python run.py nowcoder --query "简历 项目经历" --no-tag --max-requests 5  # 不限定「面经」标签
python run.py import path/to/posts.json # 导入小红书等外部文本（文件或目录均可）
python run.py refresh-images            # 为库内「有图但缺链接」的帖子补原图直链（低频）
python run.py refresh-content           # 把旧帖重抓富文本并转 Markdown（保留表格 / 代码块 / 图片位置）
python run.py ocr --type 简历 --limit 10 # 对带图帖子做离线看图摘录（OCR，见下文「图片文字摘录」）
python run.py styles                    # 列出简历风格档案
python run.py build-resume draft.md --style backend-impact --role "后端开发"   # 按风格生成 Markdown
python run.py reclassify                # 调完词典后离线重分类，不请求平台
python run.py sample                    # 用样例数据跑通全链路
python run.py stats                     # 查看分类统计
python run.py profile                   # 查看用户画像与命中的帖子
python run.py apps                      # 投递概览：漏斗 / 各版本初筛通过率 / 调整建议
python run.py capture                   # 立即截屏识别，生成一条待确认投递草稿
python run.py hotkey                    # 全局快捷键 Ctrl+Alt+J 截屏识别（需先启动 Web 服务）
python run.py export                    # 仅重新导出素材库
python run.py clear --yes               # 清空本地库
```

导入后自动生成 4 个文件到 `data/exports/`：

| 文件 | 内容 |
|---|---|
| `catalog.json` | 全量结构化索引（帖子 + 片段 + 分类标签 + 统计），便于二次开发或接 RAG |
| `素材库.md` | 按内容类型分组的帖子库，含岗位/技术栈/公司/届别标签与质量提示 |
| `简历表达参考.md` | 按「实习 / 项目」× 技术栈整理的经历描述片段与量化指标 |
| `stats.json` | 分类分布与统计口径说明 |

## 导入格式

支持 `.json` / `.csv` / `.md` / `.txt` / `.html`，传目录时递归导入所有支持文件。

- **JSON**：兼容 MediaCrawler 风格（`note_id` / `desc` / `user_nickname` / `liked_count` / `source_keyword`）、面经猎手风格（`title` / `content` / `url`）和通用字段；顶层可为数组，或 `data` / `items` / `notes` / `posts` 字段下的数组。
- **Markdown / TXT**：从浏览器复制公开帖子标题与正文即可。多篇之间用 `---`（Markdown）或 `=====`（TXT）分隔；正文里写 `原文链接：https://...` 会自动提取链接。
- **HTML**：可直接导入面经猎手生成的离线备考手册，按标题与段落自动切篇。
- **CSV**：含 `title` 与 `content`（或 `desc` / `text`）列即可。

去重规则：优先按 `note_id`，否则按「标题 + 正文前 800 字」的规范化哈希；重复时保留内容更丰富的一条。

## 牛客公开面经采集

`career_hub/nowcoder.py` 使用牛客匿名公开接口（搜索 + 讨论帖/动态帖详情），无需登录态与 Cookie：

- **低频与反封保护**：默认请求间隔 2.0 秒（下限 0.8 秒），单轮默认最多 8 篇详情、16 次总请求（`--max-details` / `--max-requests` 可调）；请求预算耗尽或命中 HTTP 429/403、风控 code 时**立即停止本轮，不做重试或换 IP 绕过**。已在 `stats.json` 的 `recent_imports` / 原始落盘报告里记录每轮 `requests` 与 `stopped_reason`。
- **增量策略**：以 `nc:{kind}:{key}` 作为 `note_id`，已入库的帖子自动跳过，重复运行不会重复请求详情。
- **默认关键词**：`后端 面经`、`AI应用 面经`、`暑期实习 面经`，可用 `--query` 覆盖；默认限定「面经」标签（id=818），加 `--no-tag` 可搜简历/项目类帖子。
- **原始数据**：每轮落盘到 `data/raw/nowcoder_*.json`，便于溯源与离线重放；详情接口失败时回退到搜索摘要并打质量标记。
- **富文本保留为 Markdown**：讨论帖详情接口返回的是富文本 HTML（标题、表格、`<pre>` 代码块、内嵌图片、引用、列表）。采集时用 `career_hub/richtext.py` 的 `html_to_markdown` 转成 Markdown 入库（`Post.content_format = "markdown"`），不再拍平成纯文本；动态帖为纯文本，图片按顺序补在正文末尾。旧库里的纯文本讨论帖用 `python run.py refresh-content` 回填（低频、限预算、命中限流即停）。
- **合规边界**：仅访问公开内容、仅个人学习整理，不商用、不高频请求。

## 分类体系与统计口径

- **内容类型（单标签）**：面经 / 简历 / 实习经历 / 项目经历 / 秋招流程 / 其他。标题命中权重 2，正文权重 1，标题含「面经」「简历」时优先。
- **岗位方向（多标签，最多 2 个）**：后端开发 / 前端开发 / AI应用开发 / 算法 / 测试开发 / 数据 / 客户端 / 产品。
- **技术栈 / 公司 / 招聘季（多标签）**：基于可解释词典匹配，命中词可在 `catalog.json` 中溯源；公司简称归一到规范名（字节 → 字节跳动、阿里 → 阿里巴巴、蚂蚁 → 蚂蚁集团、B站 → 哔哩哔哩），避免同一实体被拆成两项统计。
- **统计口径**：内容类型计数之和 = 帖子总数；岗位、技术栈、公司、招聘季按「含该标签的帖子数」统计，同一篇可计入多个标签，因此计数可重叠。**招聘季归组（`season_groups`）为单标签**，归组计数之和 = 帖子总数。
- **招聘季归组**：把细标签收敛到用户视角的「实习 / 秋招 / 春招 / 未标注」（实习 ← 暑期实习、日常实习、实习、转正；秋招 ← 秋招、提前批、校招；春招 ← 春招）。多季同时命中时按 **春招 > 秋招 > 实习** 取主类，完整多标签仍在详情页 `seasons` 中保留；原文未提招聘季则记为「未标注」，不强行猜测。
- **经历片段抽取**：主路径按「实习经历 / 项目经历」段落抽取；对含「改前 / 改后」对照的简历点评帖，若主路径为空则启用受控回退扫描，只收同时命中技术词与量化指标的改写范例，避免把吐槽与引流文案当成素材。

## 图片型面经与原图直链

小红书大量面经把完整题目放在图片里，正文只有引子。管道会给这类帖子打 `needs_ocr` 与质量提示（正文过短、图片较多但正文短、正文提示「见图 / p1 / 附图」等），在 `素材库.md` 中标记 `⚠ 质量提示`。

**已支持原图直链（只存链接，不转存文件）**：

- 牛客动态帖从 `imgMoment[].src`、讨论帖从富文本 `<img src>` / `contentImageUrls` 提取；导入的 JSON / HTML / Markdown 图片链接同样解析入库（`Post.images`）。
- 卡片以首图做封面并显示图片数，详情正文里的图片按原比例完整显示；点击任意图片在**站内看图浮层**查看大图（点图/滚轮/± 按钮放大 100%–400%，放大后拖动平移，← → 切换，Esc 复位/关闭）。
- 旧库升级自动补 `images` 列；对已标记 `image_count > 0` 但缺链接的帖子，用 `python run.py refresh-images` 或 Web「补原图链接」按钮增量补齐（最多 5 篇 / 8 次请求 / 间隔 2s，命中限流即停）。
- 合规边界不变：不下载、不转存平台图片，仅在本机展示原图链接；引用请注明原作者与原文链接。

## 帖子正文的 Markdown 展示

`career_hub/richtext.py` 负责「富文本 HTML → Markdown → 安全 HTML」三段：

- **入库**：牛客讨论帖的富文本 `<h1>-<h6>` / `<p>` / `<blockquote>` / `<ul><ol>` / `<table>` / `<pre><code>` / `<img>` / `<a>` 转成 GFM Markdown；表格转成管道表（单元格里的 `|` 会转义；**原表没有表头时用空表头占位，不把第一行数据误当表头**）；代码块保留围栏与语言标记；牛客跳转外链解包成真实地址；`<script>/<style>` 等直接丢弃。文案里 `.md` 导入的帖子本来就带 Markdown（`content_format=markdown`）。
- **展示**：详情接口 `GET /api/posts/{fingerprint}` 额外返回 `content_html` 与 `content_markdown`，前端 `v-html` 渲染在 `.article.md` 里：标题分级、表格带边框且外层可横向滚动、代码块等宽字体不折行、引用块、行内代码、外链新窗口打开；图片按原比例完整显示（不再裁成 132px 缩略图），点击正文图片直接打开站内大图浮层并可左右切换。纯文本帖子（动态帖）走 `nl2br`，保留原有换行。
- **安全**：渲染结果经 `bleach` 白名单清洗（标签 / 属性 / 协议），`javascript:` 等链接与脚本会被剔除。
- **口径**：`/api/posts` 的 `content_preview` 用 `strip_markdown` 去掉语法并压成单行，卡片上不会再出现 `###`、`| --- |`、`![..]`。
- **图片一致**：`sync_image_markdown` 保证 `images` 列表与正文图片互相补齐（正文引用的图进列表，列表里缺的图补到文末），所以详情里所有图片都能点开大图，OCR 摘录也按同一顺序。
- **回填**：`python run.py refresh-content [--max-posts 30] [--delay 2.0] [--max-requests 40]` 只处理 `source_file=nowcoder`、`nc:discuss` 开头且还不是 Markdown 的帖子；转完会重跑分类与片段抽取并重新导出。

## 图片文字摘录（离线 OCR）

简历/求助类帖子常是「正文一句话 + 简历截图」。在详情弹窗点「识图摘录」，把图里的文字识别出来（RapidOCR + ONNXRuntime，CPU 本地，不上传图片），结果写入本地 `post_ocr` 表并按图片顺序展示在详情里。

- 依赖装在项目内 `.pydeps/`（体积大，不入 git），不动 conda 环境：
  `python -m pip install --no-deps --target .pydeps rapidocr_onnxruntime shapely pyclipper`
- CLI：`python run.py ocr --type 简历 --limit 10`（按「简历优先」顺序，默认每帖最多 4 张图）；`--fingerprint` 指定单篇；`--force` 重新识别。
- 接口：`POST /api/posts/{fingerprint}/ocr`（单篇同步，单图约 5–10 秒）；`GET /api/posts/{fingerprint}` 的返回里带 `ocr` 列表；`/api/stats` 增加 `with_ocr` / `ocr_images`。
- 实测：1440×2244 简历截图约 50 行、置信度 0.9+；240×240 的牛客表情图返回空文本属正常。下载过的图片缓存在 `data/ocr_cache/`（可随时删）。
- 边界：OCR 只做原文摘录，不改写、不编造；摘录文本暂不自动进 `snippets`，需人工挑选或用规则再抽。

## 本地 Web 界面与版本管理

`python run.py web` 启动 FastAPI 服务（仅监听 127.0.0.1:8000），前端为 `web/` 下的 Vue3 + TypeScript + Vite，构建产物由 FastAPI 直接托管。开发调试可另起 `cd web && npm run dev`（5173 代理到 8000）。

九个页面：
1. **帖子库**：小红书风格多列笔记卡片流；按内容类型 / 招聘季（实习 / 秋招 / 春招 / 未标注）/ 技术栈 / 公司 / 关键词 / 我的收藏筛选，每类使用固定语义色（筛选栏、角标、详情三处一致）；有图帖子用首图做封面，无图帖子用文字封面；右下角为个人收藏按钮（♡/♥，落库到 `favorites` 表、与平台点赞数无关）；点击卡片看 Markdown 渲染的完整正文（表格可横向滚动、代码块等宽字体、图片按原比例内嵌并点击看大图），内置小批量采集、本地文件导入与低频「补原图链接」入口（Web 侧强制间隔 ≥ 2s、详情 ≤ 10 篇、总请求 ≤ 16 次）。设了用户画像后，卡片会多一个「✦ 匹配 N%」徽章并高亮命中的标签，顶部画像条可「只看命中」（不改排序）。
2. **我的画像**：手动勾选目标岗位 / 技术栈 / 目标公司 / 招聘季 / 内容类型 / 关键词，或采纳从收藏聚合出的建议；保存后帖子库立即出现匹配标记（规则与权重见下文「用户画像与帖子匹配」）。
3. **分类统计**：多维度分布、导入记录与简历表达参考片段。
4. **简历版本**：`career_hub/resume_store.py` 用 `resumes` + `resume_versions` 两张表管理。**版本只增不改**：保存即生成新版本，回滚也会新建一版（不删历史），支持载入历史版本编辑与行级 diff 对比。支持**上传 PDF**（`career_hub/resume_pdf.py`）：用 PyMuPDF 提取文字层写进正文，可直接诊断 / 对比 / 按风格生成；没有文字层的扫描件自动回退离线 OCR（前 3 页）。原件存 `data/resume_files/`（不入库），版本历史可「查看原件」（站内浮层，Chrome 内置 PDF 阅读器）/ 下载；回滚到带原件的版本会把 PDF 一并带过来；同一份 PDF 重复上传返回 409 不重复建版。上传方式：页面按钮 / 拖到编辑卡片，或见下方接口。
5. **按风格生成**：`career_hub/resume_builder.py`，选风格 → 生成 Markdown → 对照逐条改写与待补清单 → 复制 / 下载 / 存为新版本；生成结果与任意已保存版本都可「导出 PDF」（`career_hub/resume_pdf_export.py`：默认调用本机 XeLaTeX + `CAREER_HUB_RESUME_TEMPLATE_DIR` 指定的简历模板，未装 XeLaTeX 时回退 Edge 无头打印；模板不随仓库分发）。
6. **简历诊断**：`career_hub/diagnostician.py`，规则引擎 + 素材库范例检索。
7. **投递追踪**：`career_hub/applications.py`，记录每一笔投递与 7 个阶段里程碑（邀约单独记为待参加、不算通过），统计漏斗、每个简历版本的初筛通过率，并给出规则化调整建议；支持截屏识别 / 全局快捷键生成草稿、CSV 导入导出（详见下文「投递追踪与截屏识别」）。
8. **职位推荐**：`career_hub/jobs.py`，自定义信息源（链接 / 本地表格 / 腾讯文档同步）→ 三层去重、公司屏蔽、半自动投递与登记反喂（详见下文「职位推荐」）。
9. **AI 对话**：`career_hub/agent.py`，用自然语言调用同一套 MCP 工具（检索面经、诊断简历、按风格改写并保存、看投递漏斗），写操作先出预览、由你点确认才落库（详见下文「AI 对话助手」）。

页面支持 `?tab=` 直达：`posts` / `profile` / `stats` / `resumes` / `generate` / `diagnose` / `apps` / `jobs` / `chat`，例如 `http://127.0.0.1:8000/?tab=apps`。左侧切换页签时地址栏会同步（`history.replaceState`），刷新后停留在当前页；回到「帖子库」时不带 `tab` 参数。

**版本管理覆盖两层**：项目代码已 `git init` 并分阶段提交；简历内容在应用层有独立版本表。数据库文件、原始采集产物与前端构建产物在 `.gitignore` 中排除，不进 Git。

**简历 PDF 上传接口**（不依赖 python-multipart：请求体直接是 PDF 字节，`Content-Type: application/pdf`，文件名等走查询参数）：
- `POST /api/resumes/upload?filename=xxx.pdf&title=&target_role=&note=` → 201 `{resume, extracted}`，新建简历并写入 v1；
- `POST /api/resumes/{id}/versions/pdf?filename=xxx.pdf&note=` → 201 同上，存为该简历的新版本（同一 sha256 已在该简历任一版本 → 409）；
- `GET /api/resumes/{id}/versions/{v}/file` → PDF 原件（`inline`；加 `?download=1` 变 `attachment`，无原件 404）。

`extracted` 含 `{filename, pages, chars, ocr_used, ocr_pages, size, elapsed}`；单文件 ≤ 15 MB、≤ 30 页文字层，加密 PDF / 非 PDF / 识别不出文字返回 400。旧库启动时自动 `ALTER TABLE` 补列，历史版本不受影响。

## 投递追踪与截屏识别（秋招全流程记录）

`career_hub/applications.py` + `career_hub/screen_capture.py` + `career_hub/hotkey.py` + `career_hub/toast.py`，数据存在 `data/resumes.db` 的 `applications` / `application_events` 两张表（与简历库同文件，方便按版本统计）。

### 阶段模型（固定 7 个里程碑）

`投递 → 初筛通过 → 笔试 → 一面 → 二面 → 终面/HR面 → Offer`

- 每次推进记一条 `passed` 事件（带日期），挂了记一条 `failed` 事件（发生在当前待评的下一阶段）；事件只增不删，历史可追溯。
- **邀约是独立事件**（`result='invited'`）：收到「一面邀约」只记「约了哪一轮、什么时候面」，不算通过、不改变最高阶段；等「一面通过」再推进。同一阶段重复邀约会更新原记录。
- 允许跳级（免笔试直接一面、直接拿 Offer），漏斗按「最高到达阶段」折算（已通过阶段与待参加邀约阶段取较大者），所以跳级者会同时计入前面的阶段。
- 结果状态：`进行中 / 已拿 Offer / 未通过 / 已放弃`；取消「未通过」会清掉 failed 事件；停滞超 14 天（进行中且未到 Offer）会被标出。
- **投递绑定简历版本**：记录保存的是（`resume_id`, `resume_version`）快照，简历之后继续升版不影响历史统计；不指定版本时取该简历当前版本；解绑简历则版本也清空。
- 截屏识别生成的记录先落为**草稿**（`needs_review=1`），确认前不计入任何统计；同公司+岗位的进行中记录会被提示「可能重复」。

### 统计与调整建议（全部规则化、可解释）

- **漏斗**：各阶段到达数、相对上一阶段转化率、相对投递总数占比；自动找出流失最大的环节（bottleneck）。
- **按简历版本**：投递数 / 初筛通过数 / 初筛通过率 / 进面数 / Offer 数，并标出是否当前版本与版本备注。
- **按渠道 / 按月 / 按公司**：同口径的小表。
- **规则化建议**（每条都带数字依据与可执行动作，最多 6 条）：
  - `version_gap`：某版本投 ≥3 份且初筛通过率比最佳版本低 ≥25 个百分点（且至少差 2 份未过）→ 建议对比两版 diff / 回诊断；
  - `no_screening_pass`：绑定版本的投递累计 ≥3 份且初筛通过 0 份 → 问题在简历本身或岗位匹配；
  - `version_sample`：总投递 ≥5 但各版本都不到 2 份 → 样本不足，先同版本连续投 3–5 份；
  - `channel_gap`：某渠道投 ≥3 份且通过率比最佳渠道低 ≥30 个百分点 → 调整投递预算；
  - `bottleneck`：某环节流失 ≥50%（且上游 ≥4 份）→ 按环节给对应动作（初筛→改简历；笔试→刷题；面试→面经/口述口径…）；
  - `stale`：进行中且超过 14 天无进展 → 提醒跟进或标为结束，避免进行中数字虚高；
  - `unpinned` / `small_sample` / `empty`：提示补绑版本、样本少等。

### 截屏识别（Web 按钮 + 全局快捷键）

- **Web 按钮「📷 截屏识别」**：点击后 3 秒倒计时（期间切到招聘页面/邮件窗口）→ 服务端用 Pillow `ImageGrab` 抓取**当前前台窗口**区域 → 本地 RapidOCR（离线、不上传）→ 启发式抽取公司/岗位/渠道/投递日期 → 生成草稿排在页面顶部核对。
- **全局快捷键**：另开终端运行 `python run.py hotkey`（需 Web 服务在跑），在任意招聘页面按 **Ctrl+Alt+J** 即完成同样流程。截屏/识别在后台线程跑，不阻塞后续按键（识别中再按会提示「上一张还在识别中」）；进度与结果由右下角置顶小提示窗反馈（`career_hub/toast.py`：截屏中 → 已截屏识别中 → 结果摘要「已生成投递草稿 / 识别为状态更新」，点击提示窗打开「投递追踪」页），并写一行到 `data/hotkey.log`。页面每 5 秒轮询草稿，出现新草稿会提示。
- 耗时提示：整屏文字多时 RapidOCR 识别约需半分钟到一分钟（99 行文本实测 45–75 s；小窗口 5–10 s），提示窗会一直停留到出结果或报错。
- 字段抽取规则（`screen_capture.py`）：公司优先「公司：xxx」标签，其次内置/库内已知公司名命中，再次「感谢关注xx科技 / 来自xx的面试邀请」等邮件句式，最后「xx有限公司/科技/集团/银行…」后缀（会剥掉「感谢关注 / 欢迎加入」等前缀）；岗位优先标签，其次邮件长句里的「就<岗位>职位安排面试 / 应聘<岗位>岗位」等句式（先压掉 OCR 折行空白再匹配，如「职位安\n排一次面试」），再次含「实习/工程师/开发…」的短行评分；渠道按 BOSS直聘 / 牛客 / 实习僧 / 内推 / 官网 / 邮件等关键词；日期优先「投递时间」附近，忽略未来日期（截止日期不误判），默认今天；邀约额外抽取「面试日期 + 面试时间」拼成 `YYYY-MM-DD HH:MM`。**抽不到就留空让用户补，不硬猜。**
- 截图缓存在 `data/captures/`（只留最近 20 张，已 gitignore）。
- 边界：OCR 识别质量取决于截图清晰度，识别结果一律为草稿需人工确认；快捷键仅 Windows。

### 状态更新识别（截图是已有投递的进展，而不是新投递）

招聘邮件/进度页截图往往不是新投递，而是「之前投过的那家状态变了」。`screen_capture.detect_status_signal()` 对 OCR 文本做规则判定，命中则草稿标记 `kind='update'`（带 `signal_action`, `signal_stage`, `signal_label`）：

- **未通过信号**（优先判定）：「未通过 / 很遗憾 / 感谢信 / 不合适 / 不匹配 / 人才库 / 不再推进 / 岗位关闭 / 婉拒…」→ `signal_action='fail'`。
- **结果推进信号**（`action='advance'`，已确认通过，按靠后的阶段优先）：「初筛通过」→`screening`；「笔试/测评通过」→`written`；「一面通过」→`interview1`；「二面通过」→`interview2`；「终面通过」→`final`；录用/Offer/意向书→`offer`。**阶段语义是「已通过该阶段」**，所以「一面通过」推进到一面而不是二面。
- **邀约信号**（`action='invite'`）：面试邀请/面试通知/安排面试/预约面试→`interview1`（提到二面/复试→`interview2`，终面/HR 面→`final`）；笔试邀请/在线笔试/测评通知→`written`。信号附带 `when`（从「面试日期 / 面试时间」或日历行解析，如 `2026-12-29 16:00`），`signal_label` 写成「一面邀约（2026-12-29 16:00）」。确认后只写入 `result='invited'` 事件：阶段文案变为「笔试 → 一面邀约（…）」，列表按钮也从「推进到一面」变成「一面通过」；等面完收到「一面通过」再推进。
- 命中后按 公司（允许包含关系）+ 岗位（包含或留空）**匹配已有投递**（进行中优先、最近投递优先），给出建议动作：记录邀约 / 推进到某阶段 / 标记「下一阶段未通过」；已到达、已记录过同一邀约或状态不符会提示原因而不改数据。**没匹配到已有记录时，确认按钮直接「新建并记邀约 / 新建并推进 / 新建并标记未通过」**：自动新建投递记录再挂上对应事件，不需要先手动新增再补流程；识别日期若在未来（只 OCR 到面试日期）会自动回退为今天。
- 草稿仍不进统计；在顶部「待确认草稿」里可改公司/岗位重新匹配、改动作（记录邀约 / 推进阶段 / 标记未通过）与目标阶段；点确认才会真正写入一条事件并删除草稿（PATCH `needs_review=false` 或 `POST .../confirm` 皆可）。已处于目标状态或已记录过同一邀约时确认只消费草稿、不重复记事件。

### 每条记录的时间线

投递记录列表每行的「进度」列下方有「▾ 时间线（N）」按钮，点开在该行内展开纵向时间线（`ApplicationsView.vue` 的 `timelineOf()`，只读、不改数据）：

- 节点来自 `application_events`（按日期、阶段顺序）：日期 · 阶段名 · 徽标（已投递 / 已通过 / 未通过 / 待参加，事件 note 如「截屏识别：一面」跟在后面；邀约事件的节点直接显示「一面邀约（2026-12-29 16:00）」）。
- 邀约节点：`result='invited'` 渲染为琥珀色「待参加」，不当作已通过。
- 容错兜底：没有 `applied` 事件时用投递日期补「投递」节点；`outcome=offer/rejected/withdrawn` 但事件里没有对应节点时补末尾节点（未通过 / 主动放弃 / Offer）。
- 节点配色：通过绿点、未通过红点、待参加（邀约）琥珀点、放弃灰点；底部 meta 行给出记录时间、来源（手动记录 / 截屏识别 / CSV 导入）、简历版本、渠道与投递链接。
- 编辑弹窗里的「阶段记录」仍保留，用于补录跳过的阶段。

### CSV 导入导出

- 导出：`GET /api/applications/export.csv`（UTF-8 带 BOM，Excel 可直接打开），列：`公司,岗位,渠道,投递日期,简历,简历版本,结果状态,阶段记录,备注,链接`；阶段记录为 `stage=result@YYYY-MM-DD; ...`，导入可完整还原事件与结果。
- 导入：`POST /api/applications/import`（页面「导入 CSV」选文件）；按「公司+岗位+投递日期」去重跳过；简历按标题匹配库内简历，匹配不到会提示并按未绑定处理；无「阶段记录」列时可按「结果状态」重建。

### 接口与命令

- API：`GET /api/applications`（含 drafts）、`GET /api/applications/drafts`、`GET /api/applications/stats`、`GET /api/applications/options`、`POST /api/applications`、`PATCH /api/applications/{id}`、`DELETE /api/applications/{id}`、`POST /api/applications/{id}/advance`（可带 `stage` 跳级、`date`）、`POST /api/applications/{id}/fail`、`POST /api/applications/{id}/confirm`、`POST /api/applications/capture`（可传 `text` 跳过截屏）、`GET /api/applications/export.csv`、`POST /api/applications/import`。
- CLI：`python run.py apps`（打印漏斗/版本表/建议）、`python run.py capture`（立即截屏生成草稿写入库）、`python run.py hotkey`（全局快捷键）。


## 用户画像与帖子匹配

`career_hub/profile.py`：在「我的画像」页手动勾选求职偏好，或采纳从收藏聚合出的建议；保存后写入 `career_hub.db` 的 `profile` 表（单行 JSON，清空帖子库不会清掉画像）。

画像字段：`target_roles`（目标岗位，对应帖子 `job_tracks`）、`tech_stack`、`companies`、`seasons`（春招 / 秋招 / 实习，与 `season_group` 同口径，输入「暑期实习 / 校招」等会自动归一）、`content_types`、`keywords`（自由词，匹配标题 + 正文，大小写不敏感）。

匹配按规则打分（可解释，不调模型），同类命中封顶：

| 命中项 | 权重 | 上限 |
|---|---|---|
| 目标岗位 | +4 / 个 | 2 个 |
| 技术栈 | +2 / 项 | 3 项 |
| 目标公司 | +2 / 家 | 2 家 |
| 招聘季 | +2 | 1 |
| 内容类型 | +1 | 1 |
| 关键词 | +1 / 个 | 3 个 |

加权分 ÷ 12 折算为匹配度（封顶 100%）：≥66% 强、≥33% 中、其余弱。**只做标记与高亮，不改变帖子原有顺序**（库内仍按点赞数 + 标题排）。

展示：帖子卡片显示「✦ 匹配 N%」徽章 + 前 3 个命中标签，命中的标签（岗位 / 技术栈 / 公司）紫色高亮；详情弹窗给出完整命中原因（如「目标岗位：后端开发；技术栈：MySQL；内容类型：面经」）。帖子库顶部有画像摘要条，可一键「只看命中」筛选或跳去「编辑画像」；画像为空时显示引导条。

- 接口：`GET /api/profile`（画像 + 命中数 + 收藏建议 + 可选项带计数）、`PUT /api/profile`（保存，返回命中篇数）；`GET /api/posts` 每项带 `match` 字段并支持 `matched_only=true`；`GET /api/posts/{fp}` 详情同样带 `match`。
- CLI：`python run.py profile` 查看画像摘要与命中帖榜。
- 收藏建议：`suggest_from_favorites` 按收藏帖聚合岗位 / 技术栈 / 公司 / 招聘季 / 内容类型，只列出还没进画像的项，点击采纳或「全部采纳」；不自动写画像，避免黑箱。
- 边界：匹配只基于分类标签与关键词，不做语义/向量匹配；画像为空时不计算 `match`（接口返回 `null`）。


## 简历诊断规则（可解释、不调用大模型）

| 规则 | 检查内容 |
|---|---|
| R01 | 经历条目缺少可验证的量化指标 |
| R02 | 「参与 / 协助 / 负责日常」类流水账，个人贡献不清晰 |
| R03 | 缺少可被追问的技术锚点 |
| R04 | 「精通 / 熟练掌握」等技能分级用词过满 |
| R05 | 与目标岗位的高频技术关键词覆盖度 |
| R06 | 指标口径核对：孤立数字、极端值、疑似与素材库范例雷同 |
| R07 | 结构与篇幅：段落标题、字数、条目数 |
| R08 | 凑字数项与模板 / ATS 风险 |

每条建议都能指回规则编号、原文证据，以及素材库中按技术栈检索到的写法范例与来源链接。规则分从 100 起，高/中/低问题分别扣 12/6/3 分，**仅反映写法与口径完整度，不判断经历真实性，也不能替代面试官评价**。

## 按风格生成简历（风格档案 + 规则改写，不调用大模型）

`career_hub/resume_builder.py`。输入一份简历草稿（或已保存的某个版本），选一种风格，输出重排后的 Markdown、**逐条改写对照**和**待补清单**。

**底线**：只改结构、句式与措辞，**不新增数字、不升级职责、不编造经历**；缺失的量化指标 / 技术锚点不做占位杜撰，只进 `pending` 由本人补真实数据（自测里有一条硬断言：输出中的数字集合必须 ⊆ 原文数字集合）。

| 风格 id | 名称 | 关键差异 |
|---|---|---|
| `backend-impact` | 后端 / 系统岗 · 结果前置风 | 结果（前后对比 + 压测条件）前置；删自我评价 / 兴趣爱好；每条 ≤110 字、每段 ≤4 条 |
| `ai-app` | AI 应用 / Agent 岗 · 项目优先风 | **项目经历排在实习经历之前**；强调效果 → 架构 → 取舍与评测口径；每条 ≤120 字 |
| `fresh-1page` | 校招一页 · 紧凑风 | 每条 ≤80 字、每段 ≤3 条，删非证据性章节，按一页纸压缩 |
| `ats-plain` | 极简 ATS · 保真单栏风 | **不改顺序、不删章节**，只做口语清理、用词收紧与术语统一；每条 ≤140 字 |

规则目录（每处改写都带规则编号、改前、改后与理由，`changes` 可逐条对照）：

| 规则 | 内容 |
|---|---|
| S01 | 章节顺序按风格重排（`ats-plain` 声明 `keep_order`，跳过） |
| S02 | 删去与风格不符的章节 |
| S03 | 去第一人称与口语连接词（我 / 然后 / 其实…） |
| S04 | 程度用词收紧：精通 → 熟悉 |
| S05 | 技术术语大小写统一（redis → Redis、mysql → MySQL、langgraph → LangGraph） |
| S06 | 去掉「负责 / 参与」等虚词开头——**仅当后面紧跟具体动作动词**（「负责开发订单接口」→「开发订单接口」，而「负责订单接口开发」保持原样，不虚构成「主导」） |
| S07 | 结果前置：只认性能 / 效果类指标（ms、%、倍、QPS…）的分句，纯计数（如「4 个子工作流」）不前置 |
| S08 | 去掉动词后的「了」 |
| S09 | 空白 / 标点 / 中英文间距整理 |

待补清单（`pending`）分四类：`metric` 缺可复现指标、`tech` 缺技术锚点、`too_long` 超出该风格字数上限、`density` 该段条数超出建议。

生成后可直接「保存为新版本」（复用版本表，原稿保留、可 diff / 可回滚）或「另存为新简历」；Web 生成接口是**只读**的（`POST /api/resumes/generate`、`GET /api/resume-styles`），写库仍走已有的简历版本接口。

## MCP 工具层（与 Agent 对接）

`career_hub/mcp_server.py` 用 Python 标准库实现 MCP stdio 协议（JSON-RPC 2.0），**不依赖 Web 服务已启动、不依赖 mcp SDK**。已在 `~/.workbuddy/mcp.json` 注册为 `career-hub`；其他 Agent 宿主可直接以 `python run.py mcp` 启动。

22 个工具按读写分流：

| 类别 | 工具 | 说明 |
|---|---|---|
| 只读（可直接调用） | `search_posts` / `get_post_detail` / `get_stats` / `list_snippets` | 帖子检索、正文、统计、简历表达片段 |
| 只读（可直接调用） | `diagnose_resume` / `list_resumes` / `get_resume` / `compare_versions` | 规则诊断 + 范例检索、简历列表、按版本读取简历正文、行级 diff |
| 只读（可直接调用） | `list_resume_styles` / `build_resume` | 风格档案清单、按风格生成（返回 Markdown + 变更 + 待补，不写库） |
| 只读（生成文件） | `export_resume_pdf` | 把某个已保存版本按模板渲染成 PDF，并挂为该版本原件 |
| 写（**两步确认**） | `nowcoder_collect` / `import_files` | 采集与导入；首次调用只返回操作预览，不发起请求 |
| 只读（可直接调用） | `get_profile` | 读取用户画像、命中帖榜（含匹配度与命中标签）与收藏聚合建议 |
| 写（**两步确认**） | `update_profile` | 更新用户画像：只覆盖传入的字段、传空数组清空该字段；首次只返回前后摘要预览 |
| 只读（可直接调用） | `list_applications` / `application_stats` | 投递记录（含阶段事件与版本绑定）、漏斗/版本通过率/调整建议 |
| 写（**两步确认**） | `add_application` / `advance_application` | 新增投递并绑定简历版本、推进阶段（可跳级）；首次只返回预览，不落库 |
| 写（**两步确认**） | `create_resume` / `save_resume_version` / `rollback_resume` | 简历写入；首次只返回字数/目标版本预览，不落库 |

**HITL 约定**：写工具第一次调用返回 `requires_confirmation: true` 与 `preview`，Agent 需把摘要展示给用户，得到明确同意后带 `confirm: true` 再次调用。确定性护栏（指纹去重、≥2s 间隔、≤16 请求、429 即停、版本只增不改）全部留在底层代码里，不交给模型判断。

## AI 对话助手（可配置模型 + HITL）

`python run.py web` / `python run.py desktop` 后进入「AI 对话」页，用自然语言检索面经、诊断简历、按风格生成并保存新版本，或查看投递漏斗。

- **复用 MCP 工具层**：`career_hub/agent.py` 直接实例化 `MCPServer`，把 `tools()` 转成 OpenAI 兼容的 function-calling schema；22 个工具中写操作的 `confirm` 参数对模型不可见，模型无法绕过 HITL。
- **写操作两步确认**：写工具首次调用只生成操作预览卡片，用户在界面点「确认执行」后才带 `confirm=true` 落库；取消则零副作用。简历仍走「版本只增不改」与 diff。
- **确定性护栏**：单轮最多 6 轮工具调用，工具结果截断防上下文膨胀；回答只基于工具返回数据，要求带规则编号 / 统计口径出处；简历改写只走 `build_resume` / `save_resume_version` 等结构化工具，不新增数字、职责或经历。
- **会话与存储**：`data/chat.db` 保存 `chat_sessions` / `chat_messages`（含工具轨迹与 pending 状态），与帖子库 / 简历库隔离，已 gitignore。

### 模型配置（用户自配，默认 DeepSeek）

| 来源 | 说明 |
|---|---|
| 环境变量 | `CAREER_HUB_LLM_API_KEY` / `CAREER_HUB_LLM_BASE_URL` / `CAREER_HUB_LLM_MODEL` / `CAREER_HUB_LLM_PROVIDER`，优先级最高 |
| 本机文件 | `data/llm_config.json`，Web「模型配置」页保存，已 gitignore |
| 默认预设 | DeepSeek（`https://api.deepseek.com/v1` / `deepseek-chat`），另内置通义千问、智谱 GLM、Kimi 与自定义 OpenAI 兼容端点 |

接口只返回 API Key 掩码，不回显明文；未配置 Key 时其余功能全部不受影响。

### 桌面模式与隐私边界

`python run.py desktop` 启动本机桌面窗口（可选依赖 `pywebview`），未安装时自动降级为默认浏览器；全局快捷键 `Ctrl+Alt+J` 仍由 `python run.py hotkey` 独立提供。仓库不含安装包，跨平台用户走 `python run.py web` 即可。

对话时会把相关帖子片段、简历正文或投递记录发送到你配置的模型服务；不使用对话页则数据完全留在本机。

## 职位推荐（可配置信息源 + 去重 + 屏蔽 + 半自动投递）

进入「职位推荐」页，添加自己的信息源并按「最新优先」浏览，不必再翻在线表格。

![职位推荐：信息源、去重计数与推荐列表](docs/screenshots/jobs.png)

- **信息源**：支持 http(s) 链接与本地文件路径，自动识别或手动指定 JSON、CSV/TSV、XLSX（腾讯文档 / Excel 导出，标准库解析并提取单元格超链接）、Markdown 表格、HTML 表格；常见中英文列名自动映射（公司、岗位、链接、内推码、地点、行业、类型、备注），也可自定义字段映射。
- **腾讯文档一键同步**（可选，需 `pip install playwright`）：页面顶部填入 `docs.qq.com/smartsheet/...` 分享链接，点「同步并去重」即可自动读取整张表（含内推链接与内推码），无需登录、导出或读取浏览器 Cookie。实现方式是 Playwright 打开分享页让页面 JS 生成带签名的公开只读接口请求，再解码压缩数据块；未安装 Playwright 时其余信息源不受影响。
- **三层去重**：链接指纹 +「公司归一化 + 岗位归一化」去重；交叉比对「投递追踪」中的已有记录；点「不感兴趣」按公司屏蔽，可随时恢复。命中已投递或屏蔽的职位会带原因留痕，不计入待推荐。
- **半自动投递助手**：点「去投递」打开招聘页、复制内推码与当前简历版本等备用信息；提交后点「已投递，登记并去重」，自动写入投递追踪并反喂推荐列表。不代替提交公司表单，不绕过登录态与验证码。
- **内置投递浏览器**（可选，需 `pip install playwright`）：点「在内置浏览器打开」时由应用托管一个 Edge 窗口打开招聘页，登录态单独保存在 `data/apply_profile`（已 gitignore），不读取你日常浏览器的 Cookie；窗口关闭后下次会自动重新拉起；未安装 Playwright 时自动回退到系统浏览器。
- **一键填表**：先在「填表资料」里保存姓名、手机、邮箱、学校、专业、学历、毕业时间、意向城市、内推码等字段（可加「字段名=值」自定义问题，值支持 `{company}` / `{position}` 占位符；存于 `data/autofill_profile.json`，已 gitignore），再在投递助手里点「一键填表」。它会在内置浏览器打开招聘页（未打开时自动打开），扫描页面及 iframe 内的表单，按 label / placeholder / name / autocomplete 多信号识别字段并填写文本框、原生下拉、单选、Ant Design / Element 等自定义下拉，并把简历 PDF 自动上传到「简历 / 附件」字段（当前版本无原件时回退到最近带 PDF 的版本）。对 React / Vue 受控输入使用原生 setter + input/change 事件兜底；只填写、不点击提交，验证码、协议勾选、只读日期/级联控件与识别不了的字段会列在「需手动」清单里，由你核对后自行提交。
- **页面内浮窗与快捷键**：招聘页常常先落到列表 / 详情页，不一定直接是填写页。内置浏览器的每个页面（含新标签页、SPA 跳转）右下角都会注入一个可拖动的「一键填表」悬浮按钮，进入表单页后再点即可，**快捷键 `Alt+Q`** 等效；填表结果（已填 / 失败 / 需手动 / 简历附件）直接回显在浮窗里，没发现表单会提示先进入填写页。浮窗用 Shadow DOM + CSSOM 隔离页面样式与 CSP，点击通过 Playwright binding 回到应用线程执行；应用侧「一键填表」在页面还不是表单时会提示改用浮窗。页面里加载不出来的第三方 iframe（统计 / 客服 / 验证码等）会按 3 秒超时跳过，不会把填表卡死；单次填表总时长上限 90 秒（超时字段归入「需手动」），浮窗 2 分钟收不到结果会自动恢复并提示重试。
- **存储**：`data/jobs.db` 保存 `job_sources` / `job_items` / `blocked_companies`，已 gitignore；除拉取你配置的来源外不联网上传数据。

## 下一步可做

- **多 Agent 编排与轨迹回放**：当前已实现单 Agent 工具循环与 HITL，可进一步加分层路由与子 Agent（采集规划 / 分类复核 / 诊断 / 生成润色），带置信度阈值与轨迹回放；确定性逻辑仍留在代码里，模型只做意图规划、低置信复核与措辞润色。
- **接入外部生成器**：[resume-builder](https://github.com/StoneLL1/resume-builder)（Typst 模板）、[FaceTomato](https://github.com/Infinityay/FaceTomato)（JD 匹配与面经检索）——把本项目的 `素材库.md` 与风格档案当输入。
- **面试复盘与提醒**：在投递追踪基础上给每个阶段加日程提醒（笔试时间/面试时间）、面经题目记录与复盘笔记，并按公司自动串起「投递 → 面试 → 结果」时间线。
- **小红书自动采集**：维持手工 / 半自动导入（合规边界见上）。

无论接哪一层，底线不变：**参考写法，不照抄经历，不虚构指标**。

## 自测

```bash
python -m unittest discover -s tests -v    # 215 项核心用例
python tests/api_smoke.py                  # Web 接口冒烟（需先启动 python run.py web）
```

核心用例覆盖：多格式导入、去重、分类与 OCR 标记、公司别名归一、招聘季归组、收藏幂等与清空、原图直链提取与旧库迁移/补图幂等、片段抽取、改写范例回退与千分位指标、重分类幂等性、牛客 HTML 解析、请求预算与 429 限流即停、简历版本创建/保存/对比/回滚、规则诊断与范例检索、风格档案与章节解析（别名/行内标题/同名合并）、不新增数字断言、S01–S09 改写规则、弱动词仅在动词前剥离、结果前置只认性能指标、四类待补清单、生成后存为新版本并可被诊断、MCP 握手/工具清单/只读调用/写操作两步确认/stdio 子进程传输、端到端样例导出、用户画像清洗与招聘季归一、匹配打分与封顶权重、收藏聚合建议、画像存储与清空隔离、MCP 画像工具两步确认与字段合并、投递阶段推进/跳级/未通过/恢复/错误边界、版本绑定快照与升版不影响历史、草稿确认与查重、漏斗累计口径、版本/渠道/公司/月度统计、版本差距与渠道差距与瓶颈与停滞建议、CSV 往返与去重、截屏字段抽取（BOSS 页面/标签/内推/未来日期忽略/缺省值）、投递追踪 Web 接口全流程（CRUD/草稿/导出导入/选项）与 MCP 投递工具、模型配置预设/掩码/环境变量优先级、对话工具循环与写操作 HITL 确认/取消、单轮轮数护栏、对话会话与 Web 接口、职位信息源解析/去重/公司屏蔽/半自动投递与登记反喂、职位推荐 Web 接口、邀约与推进信号区分/无匹配自动新建/邮件岗位抽取、AI 对话卡片与会话、简历 PDF 导出。

> `api_smoke.py` 默认打 `http://127.0.0.1:8000`，可用环境变量 `CAREER_HUB_BASE` 指向其他端口。
