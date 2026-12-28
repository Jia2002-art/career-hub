"""本地 Web 一键启动器（launcher / tray / hotkey 集成）单测。"""

from __future__ import annotations

import http.server
import json
import socket
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from career_hub import launcher  # noqa: E402
from career_hub.tray import TrayAction, TrayApp  # noqa: E402


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


class _FakeCareerHubHandler(http.server.BaseHTTPRequestHandler):
    delivered = 0

    def do_GET(self) -> None:
        if self.path == "/api/stats":
            body = json.dumps({"posts": 12, "snippets": 5}).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
        else:
            self.send_response(404)
            self.end_headers()

    def do_POST(self) -> None:
        if self.path == "/api/ui/navigate":
            length = int(self.headers.get("Content-Length") or 0)
            raw = self.rfile.read(length) if length else b"{}"
            payload = json.loads(raw.decode("utf-8"))
            body = json.dumps({"delivered": self.delivered, "tab": payload.get("tab", "posts")}).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
        else:
            self.send_response(404)
            self.end_headers()

    def log_message(self, format: str, *args) -> None:
        return


class _FakeOtherHandler(http.server.BaseHTTPRequestHandler):
    def do_GET(self) -> None:
        self.send_response(200)
        self.end_headers()
        self.wfile.write(b"hello world")

    def log_message(self, format: str, *args) -> None:
        return


class LauncherTests(unittest.TestCase):
    def test_build_url(self) -> None:
        self.assertEqual(launcher.build_url(8000), "http://127.0.0.1:8000")
        self.assertEqual(launcher.build_url(8000, "posts"), "http://127.0.0.1:8000")
        self.assertEqual(launcher.build_url(8000, "apps"), "http://127.0.0.1:8000/?tab=apps")
        self.assertEqual(launcher.build_url(8001, "CHAT"), "http://127.0.0.1:8001/?tab=chat")
        self.assertEqual(launcher.build_url(8000, "unknown"), "http://127.0.0.1:8000")

    def test_detect_running_career_hub_and_reuse(self) -> None:
        port = _free_port()
        httpd = http.server.ThreadingHTTPServer(("127.0.0.1", port), _FakeCareerHubHandler)
        t = threading.Thread(target=httpd.serve_forever, daemon=True)
        t.start()
        try:
            self.assertTrue(launcher.is_port_open(port))
            self.assertTrue(launcher.is_career_hub_running(port))
            with mock.patch("career_hub.launcher.webbrowser.open") as m_open:
                code = launcher.run_web(port=port, tab="apps", open_browser=True, enable_hotkey=False)
                self.assertEqual(code, 0)
                m_open.assert_called_once_with(f"http://127.0.0.1:{port}/?tab=apps")
        finally:
            httpd.shutdown()
            httpd.server_close()

    def test_detect_other_service_on_port_fails_cleanly(self) -> None:
        port = _free_port()
        httpd = http.server.ThreadingHTTPServer(("127.0.0.1", port), _FakeOtherHandler)
        t = threading.Thread(target=httpd.serve_forever, daemon=True)
        t.start()
        try:
            self.assertTrue(launcher.is_port_open(port))
            self.assertFalse(launcher.is_career_hub_running(port))
            with mock.patch("career_hub.launcher.webbrowser.open") as m_open:
                code = launcher.run_web(port=port, open_browser=True, enable_hotkey=False)
                self.assertEqual(code, 1)
                m_open.assert_not_called()
        finally:
            httpd.shutdown()
            httpd.server_close()

    def test_wait_until_ready_returns_false_when_thread_dead(self) -> None:
        port = _free_port()
        dead = threading.Thread(target=lambda: None)
        dead.start()
        dead.join()
        self.assertFalse(launcher.wait_until_ready(port, dead, timeout=1.0, interval=0.05))

    def test_ensure_stdio_redirects_none_streams(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            log_path = Path(tmp) / "server.log"
            orig_out, orig_err = sys.stdout, sys.stderr
            try:
                sys.stdout = None  # type: ignore[assignment]
                sys.stderr = None  # type: ignore[assignment]
                launcher._ensure_stdio(log_path)
                self.assertIsNotNone(sys.stdout)
                self.assertIsNotNone(sys.stderr)
                print("hello launcher log")
                sys.stdout.flush()
                sys.stdout.close()
            finally:
                sys.stdout, sys.stderr = orig_out, orig_err
            self.assertIn("hello launcher log", log_path.read_text(encoding="utf-8"))

    def test_open_or_focus_tab_reuses_existing_without_new_tab(self) -> None:
        port = _free_port()
        _FakeCareerHubHandler.delivered = 1
        httpd = http.server.ThreadingHTTPServer(("127.0.0.1", port), _FakeCareerHubHandler)
        t = threading.Thread(target=httpd.serve_forever, daemon=True)
        t.start()
        try:
            with mock.patch("career_hub.launcher.webbrowser.open") as m_open, \
                 mock.patch("career_hub.launcher.focus_career_hub_window", return_value=True) as m_focus:
                mode = launcher.open_or_focus_tab(port, "apps")
                self.assertEqual(mode, "reused")
                m_open.assert_not_called()
                m_focus.assert_called_once()
        finally:
            _FakeCareerHubHandler.delivered = 0
            httpd.shutdown()
            httpd.server_close()

    def test_tray_app_init(self) -> None:
        app = TrayApp(
            tooltip="Career Hub",
            actions=[TrayAction("打开", lambda: None, default=True), TrayAction("-"), TrayAction("退出", lambda: None)],
        )
        self.assertEqual(app.tooltip, "Career Hub")
        self.assertEqual(len(app.actions), 3)


if __name__ == "__main__":
    unittest.main()
