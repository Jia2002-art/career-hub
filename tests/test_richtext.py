"""富文本转 Markdown、Markdown 渲染与旧帖回填测试（全离线，不发网络请求）。"""

from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from fastapi.testclient import TestClient  # noqa: E402

from career_hub.models import Post  # noqa: E402
from career_hub.nowcoder import NowcoderCollector, sync_image_markdown  # noqa: E402
from career_hub.pipeline import run_refresh_content  # noqa: E402
from career_hub.richtext import (  # noqa: E402
    ensure_images_in_markdown,
    html_to_markdown,
    markdown_image_urls,
    markdown_to_html,
    strip_markdown,
)
from career_hub.store import Store  # noqa: E402
from career_hub.web_api import create_app  # noqa: E402

IMG1 = "https://uploadfiles.nowcoder.com/images/a.png"
IMG2 = "https://uploadfiles.nowcoder.com/images/b.png"

RICH_HTML = """
<h1>写在前面</h1>
<p><img alt="alt" src="https://uploadfiles.nowcoder.com/images/a.png#pic_center"></p>
<blockquote><p>栏目说明：<strong>重点</strong>内容</p></blockquote>
<p>普通段落，带 <code>inline_code</code> 与 <em>斜体</em>，外链
<a href="https://gw-c.nowcoder.com/api/sparta/jump/link?link=https%3A%2F%2Fgithub.com%2Fx%2Fy">GitHub</a>。</p>
<h2>二面</h2>
<h3>1. 记忆怎么存</h3>
<p>回答：</p>
<table>
<thead><tr><th>信息</th><th>实现</th><th>边界</th></tr></thead>
<tbody>
<tr><td>目标、约束</td><td>结构化状态 | 检查点</td><td>每次恢复先读取</td></tr>
<tr><td>近期消息</td><td>窗口</td></tr>
</tbody>
</table>
<pre class="prettyprint"><code class="language-sql">SELECT o.order_id
FROM ods_order o
WHERE o.dt = '${bizdate}'
  AND o.status IN ('PAID');</code></pre>
<ul><li>要点一</li><li>要点二<ul><li>子要点</li></ul></li></ul>
<ol><li>第一步</li><li>第二步</li></ol>
<pre><code class="language-math">\\frac{a}{b}</code></pre>
<script>alert("xss")</script>
<p>结尾 <img alt="图二" src="https://uploadfiles.nowcoder.com/images/b.png"></p>
"""


class HtmlToMarkdownTests(unittest.TestCase):
    def setUp(self) -> None:
        self.md = html_to_markdown(RICH_HTML)

    def test_headings_and_paragraphs(self) -> None:
        self.assertIn("# 写在前面", self.md)
        self.assertIn("## 二面", self.md)
        self.assertIn("### 1. 记忆怎么存", self.md)
        self.assertIn("**重点**", self.md)
        self.assertIn("`inline_code`", self.md)
        self.assertIn("*斜体*", self.md)

    def test_quote_and_links(self) -> None:
        self.assertIn("> 栏目说明：**重点**内容", self.md)
        # 牛客跳转链接解包为真实地址
        self.assertIn("[GitHub](https://github.com/x/y)", self.md)
        self.assertNotIn("jump/link", self.md)

    def test_table_to_gfm(self) -> None:
        self.assertIn("| 信息 | 实现 | 边界 |", self.md)
        self.assertIn("| --- | --- | --- |", self.md)
        self.assertIn("| 目标、约束 | 结构化状态 \\| 检查点 | 每次恢复先读取 |", self.md)
        # 缺失单元格补空
        self.assertIn("| 近期消息 | 窗口 |  |", self.md)

    def test_code_fences(self) -> None:
        self.assertIn("```sql\nSELECT o.order_id\nFROM ods_order o", self.md)
        self.assertIn("  AND o.status IN ('PAID');\n```", self.md)
        self.assertIn("```math\n\\frac{a}{b}\n```", self.md)

    def test_lists(self) -> None:
        self.assertIn("- 要点一", self.md)
        self.assertIn("- 要点二", self.md)
        self.assertIn("    - 子要点", self.md)
        self.assertIn("1. 第一步", self.md)
        self.assertIn("2. 第二步", self.md)

    def test_images_strip_fragment_and_scripts_removed(self) -> None:
        self.assertIn(f"![alt]({IMG1})", self.md)
        self.assertIn(f"![图二]({IMG2})", self.md)
        self.assertNotIn("#pic_center", self.md)
        self.assertNotIn("alert", self.md)
        self.assertNotIn("<script", self.md)

    def test_empty_input(self) -> None:
        self.assertEqual(html_to_markdown(""), "")
        self.assertEqual(html_to_markdown("   "), "")

    def test_plain_string_without_tags_is_untouched_by_html_path(self) -> None:
        # 普通文本（无标签）不走富文本路径，纯文本仍然原样
        self.assertNotIn("<", html_to_markdown("一行一行的纯文本\n第二行"))


class MarkdownRenderTests(unittest.TestCase):
    def test_strip_markdown_for_preview(self) -> None:
        md = "# 标题\n\n| a | b |\n| --- | --- |\n| 1 | 2 |\n\n**加粗** 和 ![图](http://x/y.png) 和 [链接](http://z)\n\n```py\nprint(1)\n```"
        plain = strip_markdown(md)
        self.assertNotIn("#", plain)
        self.assertNotIn("**", plain)
        self.assertNotIn("![", plain)
        self.assertNotIn("|", plain)
        self.assertNotIn("---", plain)
        self.assertIn("加粗", plain)
        self.assertIn("链接", plain)
        self.assertIn("标题", plain)

    def test_markdown_to_html_renders_gfm_and_sanitizes(self) -> None:
        md = (
            "## 小节\n\n| 列A | 列B |\n| --- | --- |\n| 1 | 2 |\n\n"
            "```sql\nSELECT 1;\n```\n\n"
            f"![图]({IMG1})\n\n"
            "<script>alert(1)</script>\n\n"
            "[坏链](javascript:alert(1)) 和 [好链](https://example.com)\n"
        )
        html = markdown_to_html(md)
        self.assertIn("<h2>小节</h2>", html)
        self.assertIn('<div class="md-table-wrap"><table>', html)
        self.assertIn("<th>列A</th>", html)
        self.assertIn('<code class="language-sql">SELECT 1;', html)
        self.assertIn('<img loading="lazy"', html)
        self.assertIn(IMG1, html)
        self.assertNotIn("<script", html)
        self.assertNotIn("javascript:alert", html)
        self.assertIn('rel="noopener noreferrer"', html)
        self.assertIn("https://example.com", html)

    def test_headerless_table_keeps_first_row_as_data(self) -> None:
        md = html_to_markdown(
            "<table><tbody><tr><td>40 分</td><td>看日志改完重跑</td></tr>"
            "<tr><td>85 分</td><td>先止损再定位</td></tr></tbody></table>"
        )
        lines = md.splitlines()
        self.assertEqual(lines[0], "|  |  |")
        self.assertEqual(lines[2], "| 40 分 | 看日志改完重跑 |")
        html = markdown_to_html(md)
        self.assertNotIn("<thead>", html)
        self.assertIn("<td>40 分</td>", html)
        self.assertIn("<td>85 分</td>", html)

    def test_markdown_to_html_keeps_plain_text_line_breaks(self) -> None:
        html = markdown_to_html("第一行\n第二行\n\n新段落")
        self.assertIn("第一行<br", html)
        self.assertIn("<p>新段落</p>", html)

    def test_ensure_images_in_markdown(self) -> None:
        md = "正文\n\n![已有](https://a.com/1.png)"
        out = ensure_images_in_markdown(md, ["https://a.com/1.png", "https://a.com/2.png"])
        self.assertEqual(out.count("https://a.com/1.png"), 1)
        self.assertIn("![图片](https://a.com/2.png)", out)
        self.assertEqual(markdown_image_urls(out), ["https://a.com/1.png", "https://a.com/2.png"])

    def test_sync_image_markdown_merges_both_directions(self) -> None:
        post = Post(content="正文无图", images=[IMG2])
        sync_image_markdown(post)
        self.assertEqual(post.images, [IMG2])
        self.assertIn(f"![图片]({IMG2})", post.content)

        post2 = Post(content=f"![图]({IMG1})", images=[IMG2])
        sync_image_markdown(post2)
        self.assertEqual(post2.images, [IMG1, IMG2])
        self.assertIn(IMG1, post2.content)
        self.assertIn(IMG2, post2.content)


class NowcoderRichContentTests(unittest.TestCase):
    def test_fetch_detail_prefers_rich_markdown(self) -> None:
        collector = NowcoderCollector(delay=0.8)
        detail = {"title": "AI 面经", "content": RICH_HTML, "userBrief": {"nickname": "作者"},
                  "frequencyData": {"likeCnt": 9}, "createdAt": 1770000000000}
        with mock.patch.object(collector, "_request_json", return_value={"success": True, "data": detail}):
            post = collector.fetch_detail({"kind": "discuss", "key": "998877", "preview": {}})
        self.assertIsNotNone(post)
        self.assertEqual(post.content_format, "markdown")
        self.assertIn("| 信息 | 实现 | 边界 |", post.content)
        self.assertIn("```sql", post.content)
        self.assertNotIn("#pic_center", post.content)
        self.assertIn(IMG1, post.images)
        self.assertIn(IMG2, post.images)

    def test_fetch_detail_plain_moment_appends_images(self) -> None:
        collector = NowcoderCollector(delay=0.8)
        detail = {"title": "字节一面", "content": "1. 自我介绍\n2. 项目追问",
                  "imgMoment": [{"src": IMG1}], "userBrief": {"nickname": "A"}}
        with mock.patch.object(collector, "_request_json", return_value={"success": True, "data": detail}):
            post = collector.fetch_detail({"kind": "moment", "key": "abc123", "preview": {}})
        self.assertEqual(post.content_format, "text")
        self.assertIn("1. 自我介绍", post.content)
        self.assertIn(f"![图片]({IMG1})", post.content)
        self.assertEqual(post.images, [IMG1])


class RefreshContentTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.base = Path(self.tmp.name)

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def _legacy_post(self, store: Store) -> Post:
        post = Post(
            note_id="nc:discuss:123456", title="AI 面经",
            content="写在前面\n\n一个表格被拍平了\n\nSELECT 1\nFROM t",
            content_format="text", url="https://www.nowcoder.com/discuss/123456",
            source_file="nowcoder", fingerprint="id:nc:discuss:123456",
        )
        store.save_posts([post], {}, record_import=False)
        return post

    def test_backfill_turns_plain_post_into_markdown(self) -> None:
        store = Store(self.base / "hub.db")
        self._legacy_post(store)
        detail = {"content": RICH_HTML, "userBrief": {"nickname": "作者"}}
        with mock.patch.object(NowcoderCollector, "_throttle", lambda self: None), \
             mock.patch.object(NowcoderCollector, "_request_json",
                               lambda self, url, payload=None: {"success": True, "data": detail}):
            result = run_refresh_content(store, max_posts=10, delay=2.0)
        self.assertEqual(result["targets"], 1)
        self.assertEqual(result["updated"], 1)
        self.assertEqual(result["posts_with_tables"], 1)
        self.assertEqual(result["posts_with_code_blocks"], 1)
        self.assertEqual(result["stopped_reason"], "")

        saved = store.load_posts()[0]
        self.assertEqual(saved.content_format, "markdown")
        self.assertIn("| 信息 | 实现 | 边界 |", saved.content)
        self.assertIn("```sql", saved.content)
        self.assertIn(IMG1, saved.images)
        self.assertIn(IMG2, saved.images)

        # 第二次运行没有可回填对象
        again = run_refresh_content(store, max_posts=10, delay=2.0)
        self.assertEqual(again["targets"], 0)
        self.assertEqual(again["updated"], 0)

    def test_backfill_marks_format_even_when_content_already_matches(self) -> None:
        store = Store(self.base / "hub.db")
        self._legacy_post(store)
        md = html_to_markdown(RICH_HTML)
        # 模拟上次回填写入了 Markdown 正文，但格式标记没落库（仍是 text）
        for p in store.load_posts():
            p.content, p.content_format = md, "text"
            store.save_posts([p], {}, record_import=False)
        detail = {"content": RICH_HTML, "userBrief": {"nickname": "作者"}}
        with mock.patch.object(NowcoderCollector, "_throttle", lambda self: None), \
             mock.patch.object(NowcoderCollector, "_request_json",
                               lambda self, url, payload=None: {"success": True, "data": detail}):
            result = run_refresh_content(store, max_posts=10, delay=2.0)
        self.assertEqual(result["updated"], 1)
        self.assertEqual(store.load_posts()[0].content_format, "markdown")

    def test_backfill_stops_on_rate_limit(self) -> None:
        from career_hub.nowcoder import PlatformRateLimit
        store = Store(self.base / "hub.db")
        self._legacy_post(store)

        def boom(self, url, payload=None):
            raise PlatformRateLimit("HTTP 429，停止本轮")

        with mock.patch.object(NowcoderCollector, "_throttle", lambda self: None), \
             mock.patch.object(NowcoderCollector, "_request_json", boom):
            result = run_refresh_content(store, max_posts=10, delay=2.0)
        self.assertEqual(result["updated"], 0)
        self.assertIn("429", result["stopped_reason"])
        # 原内容保持不变
        saved = store.load_posts()[0]
        self.assertEqual(saved.content_format, "text")


class PostDetailApiTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        d = Path(self.tmp.name)
        self.app = create_app(
            db_path=d / "hub.db", resume_db_path=d / "resumes.db",
            export_dir=d / "exports", raw_dir=d / "raw",
        )
        self.client = TestClient(self.app)
        store = Store(d / "hub.db")
        post = Post(
            note_id="nc:discuss:1", title="AI 面经 面经", fingerprint="id:nc:discuss:1",
            content=("## 二面\n\n| 列A | 列B |\n| --- | --- |\n| 1 | 2 |\n\n"
                     "```sql\nSELECT 1;\n```\n\n" + f"![示意]({IMG1})"),
            content_format="markdown", images=[IMG1], url="https://www.nowcoder.com/discuss/1",
            source_file="nowcoder",
        )
        store.save_posts([post], {}, record_import=False)

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_list_preview_is_plain_text(self) -> None:
        res = self.client.get("/api/posts?limit=10")
        self.assertEqual(res.status_code, 200)
        item = res.json()["items"][0]
        preview = item["content_preview"]
        self.assertIn("二面", preview)
        self.assertNotIn("##", preview)
        self.assertNotIn("| ---", preview)
        self.assertNotIn("```", preview)
        self.assertNotIn("![", preview)
        self.assertEqual(item["content"], "")

    def test_detail_returns_markdown_html_and_synced_images(self) -> None:
        res = self.client.get("/api/posts/id:nc:discuss:1")
        self.assertEqual(res.status_code, 200)
        data = res.json()
        self.assertEqual(data["content_format"], "markdown")
        html = data["content_html"]
        self.assertIn('<div class="md-table-wrap"><table>', html)
        self.assertIn("<th>列A</th>", html)
        self.assertIn('<code class="language-sql">', html)
        self.assertIn('<img loading="lazy"', html)
        self.assertIn(IMG1, html)
        # content_markdown 也带图片，且图片都在 images 里（点击可打开大图）
        self.assertIn("![示意](", data["content_markdown"])
        self.assertEqual(data["images"], [IMG1])

    def test_detail_image_only_post_still_renders_images(self) -> None:
        store = Store(Path(self.tmp.name) / "hub.db")
        post = Post(note_id="nc:moment:9", title="纯图片", fingerprint="id:nc:moment:9",
                    content="正文很短", content_format="text", images=[IMG2], source_file="nowcoder")
        store.save_posts([post], {}, record_import=False)
        data = self.client.get("/api/posts/id:nc:moment:9").json()
        self.assertIn(IMG2, data["content_html"])
        self.assertIn("正文很短", data["content_html"])


if __name__ == "__main__":
    unittest.main()
