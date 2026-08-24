"""crawler_core 纯函数单元测试（不依赖 tkinter / 网络）。"""

import os
import shutil
import socket
import tempfile
import threading
import unittest
import unittest.mock as mock  # 用于 RobotsChecker fail-open 等需要替换网络路径的用例
from http.server import BaseHTTPRequestHandler, HTTPServer
from urllib.parse import urlparse

import requests
from bs4 import BeautifulSoup

import crawler_core as core


class _FakeImageHandler(BaseHTTPRequestHandler):
    """本地测试用 HTTP 服务：返回一小段伪 PNG 字节。"""

    BODY = b"\x89PNG\r\n\x1a\n" + b"\x00" * 2048  # 2057 字节

    def do_GET(self):
        self.send_response(200)
        self.send_header("Content-Type", "image/png")
        self.send_header("Content-Length", str(len(self.BODY)))
        self.end_headers()
        self.wfile.write(self.BODY)

    def log_message(self, *args):
        pass


def _free_port():
    s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    return port


class TestIsImageUrl(unittest.TestCase):
    def test_valid_extensions(self):
        for u in [
            "https://x.com/a.jpg",
            "https://x.com/a.JPEG",
            "https://x.com/path/a.png?w=100",
            "https://x.com/a.webp",
            "https://x.com/favicon.ico",
        ]:
            self.assertTrue(core.is_image_url(u), u)

    def test_invalid(self):
        self.assertFalse(core.is_image_url("https://x.com/images/page"))
        self.assertFalse(core.is_image_url("https://x.com/a.txt"))
        self.assertFalse(core.is_image_url("data:image/png;base64,xxxx"))
        self.assertFalse(core.is_image_url(""))


class TestParseSrcset(unittest.TestCase):
    def test_basic(self):
        srcset = "img-320.jpg 320w, img-640.jpg 640w, img-1x.jpg"
        self.assertEqual(
            core.parse_srcset(srcset),
            ["img-320.jpg", "img-640.jpg", "img-1x.jpg"],
        )

    def test_empty(self):
        self.assertEqual(core.parse_srcset(""), [])
        self.assertEqual(core.parse_srcset(None), [])


class TestExtractCssUrls(unittest.TestCase):
    def test_url_variants(self):
        css = (
            "background:url(img/a.png);"
            "background-image: url('b.jpg');"
            "background: url( \"c.webp\" );"
            "background: url(data:image/png;base64,xxx);"  # 应被排除
        )
        urls = core.extract_css_urls(css)
        self.assertIn("img/a.png", urls)
        self.assertIn("b.jpg", urls)
        self.assertIn("c.webp", urls)
        self.assertNotIn("data:image/png;base64,xxx", urls)


class TestExtractImageUrls(unittest.TestCase):
    HTML = """
    <html><body>
      <img src="/a.jpg">
      <img data-src="https://x.com/b.png">
      <img srcset="c-320.jpg 320w, c-640.jpg 640w">
      <picture>
        <source srcset="d-1x.webp 1x, d-2x.webp 2x">
        <img src="fallback.gif">
      </picture>
      <div style="background-image:url(/e.png)"></div>
      <style>
        .banner { background: url('https://x.com/f.jpg'); }
      </style>
      <a href="/page.html">不是图片</a>
      <img src="/not-image.txt">
    </body></html>
    """

    def test_extracts_all_sources(self):
        soup = BeautifulSoup(self.HTML, "html.parser")
        urls = core.extract_image_urls(soup, "https://x.com/page")
        expected = {
            "https://x.com/a.jpg",
            "https://x.com/b.png",
            "https://x.com/c-320.jpg",
            "https://x.com/c-640.jpg",
            "https://x.com/d-1x.webp",
            "https://x.com/d-2x.webp",
            "https://x.com/fallback.gif",
            "https://x.com/e.png",
            "https://x.com/f.jpg",
        }
        self.assertEqual(set(urls), expected)

    def test_dedup(self):
        soup = BeautifulSoup(
            '<img src="a.jpg"><img src="a.jpg">', "html.parser"
        )
        urls = core.extract_image_urls(soup, "https://x.com/")
        self.assertEqual(urls, ["https://x.com/a.jpg"])


class TestGetUniqueFilename(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()

    def test_basic(self):
        name = core.get_unique_filename(self.tmp, "photo.jpg", 0)
        self.assertEqual(name, "photo.jpg")

    def test_collision_adds_suffix(self):
        path = os.path.join(self.tmp, "photo.jpg")
        with open(path, "w") as f:
            f.write("x")
        name = core.get_unique_filename(self.tmp, "photo.jpg", 1)
        self.assertEqual(name, "photo_1.jpg")
        # 再冲突一次
        with open(os.path.join(self.tmp, "photo_1.jpg"), "w") as f:
            f.write("x")
        name2 = core.get_unique_filename(self.tmp, "photo.jpg", 1)
        self.assertEqual(name2, "photo_2.jpg")

    def test_illegal_chars_sanitized(self):
        # 注意：base 在实际使用中来自 os.path.basename(urlparse(url).path)，
        # 不会带 ? 等查询分隔符；这里用 * 和 : 验证非法字符被替换。
        name = core.get_unique_filename(self.tmp, "a*b:c.png", 0)
        self.assertNotIn("*", name)
        self.assertNotIn(":", name)
        self.assertTrue(name.endswith(".png"))

    def test_no_extension_fallback(self):
        name = core.get_unique_filename(self.tmp, "noext", 7)
        self.assertEqual(name, "image_7.jpg")


class TestDownloadImageOffline(unittest.TestCase):
    """不联网，仅验证 stop_check 能在下载过程中中断。"""

    def test_stop_check_interrupts(self):
        # 指向一个会保持连接但极慢的地址不可靠，这里用一个本地不存在的
        # 大文件 URL 配合 stop_check 立即返回 True 来验证 InterruptedError。
        # 同时传入 session= 以覆盖连接池分支。
        def always_stop():
            return True

        with self.assertRaises(InterruptedError):
            core.download_image(
                "https://x.com/a.jpg",
                "should_not_be_written.jpg",
                session=requests.Session(),
                stop_check=always_stop,
                retries=1,
                timeout=2,
            )


class _FlakyHandler(BaseHTTPRequestHandler):
    """测试重试用：前 fail_times 次返回 500，之后返回正常图片。"""

    BODY = b"\x89PNG\r\n\x1a\n" + b"\x00" * 1024

    def do_GET(self):
        self.server._calls += 1
        if self.server._calls <= self.server.fail_times:
            self.send_response(500)
            self.end_headers()
            return
        self.send_response(200)
        self.send_header("Content-Type", "image/png")
        self.send_header("Content-Length", str(len(self.BODY)))
        self.end_headers()
        self.wfile.write(self.BODY)

    def log_message(self, *args):
        pass


class TestDownloadReturnsBytes(unittest.TestCase):
    def test_returns_written_bytes(self):
        port = _free_port()
        server = HTTPServer(("127.0.0.1", port), _FakeImageHandler)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        tmp = tempfile.mkdtemp()
        try:
            url = f"http://127.0.0.1:{port}/a.png"
            fp = os.path.join(tmp, "a.png")
            written = core.download_image(url, fp)
            self.assertTrue(os.path.exists(fp))
            # 返回的字节数应等于实际落盘的文件大小
            self.assertEqual(written, os.path.getsize(fp))
            self.assertEqual(written, len(_FakeImageHandler.BODY))
        finally:
            server.shutdown()
            server.server_close()
            shutil.rmtree(tmp, ignore_errors=True)

    def test_retry_does_not_double_count(self):
        """重试成功时，返回值只计最终一次传输，不会因失败尝试而虚高。"""
        port = _free_port()
        server = HTTPServer(("127.0.0.1", port), _FlakyHandler)
        server._calls = 0
        server.fail_times = 2
        threading.Thread(target=server.serve_forever, daemon=True).start()
        tmp = tempfile.mkdtemp()
        try:
            url = f"http://127.0.0.1:{port}/a.png"
            fp = os.path.join(tmp, "a.png")
            # 前 2 次 500、第 3 次成功（retries=3）
            written = core.download_image(url, fp, retries=3, backoff=0)
            self.assertTrue(os.path.exists(fp))
            self.assertEqual(written, len(_FlakyHandler.BODY))
            self.assertEqual(written, os.path.getsize(fp))
        finally:
            server.shutdown()
            server.server_close()
            shutil.rmtree(tmp, ignore_errors=True)

    def test_progress_callback_called_per_chunk(self):
        """progress_callback 逐块触发，单次成功下载时累计值等于文件大小（实时显示用）。"""
        port = _free_port()
        server = HTTPServer(("127.0.0.1", port), _FakeImageHandler)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        tmp = tempfile.mkdtemp()
        try:
            url = f"http://127.0.0.1:{port}/a.png"
            fp = os.path.join(tmp, "a.png")
            seen = []
            core.download_image(url, fp, progress_callback=seen.append)
            self.assertGreater(len(seen), 0)
            # 单次成功（无重试）下，实时回调累计值应等于落盘大小
            self.assertEqual(sum(seen), os.path.getsize(fp))
        finally:
            server.shutdown()
            server.server_close()
            shutil.rmtree(tmp, ignore_errors=True)


class TestFetchImageBytes(unittest.TestCase):
    def test_returns_image_bytes(self):
        port = _free_port()
        server = HTTPServer(("127.0.0.1", port), _FakeImageHandler)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        try:
            url = f"http://127.0.0.1:{port}/a.png"
            raw = core.fetch_image_bytes(url)
            self.assertEqual(raw, _FakeImageHandler.BODY)
        finally:
            server.shutdown()
            server.server_close()

    def test_over_max_bytes_raises(self):
        """超过 max_bytes 时应抛 ValueError（用于跳过该图预览）。"""
        port = _free_port()
        server = HTTPServer(("127.0.0.1", port), _FakeImageHandler)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        try:
            url = f"http://127.0.0.1:{port}/a.png"
            with self.assertRaises(ValueError):
                core.fetch_image_bytes(url, max_bytes=100)  # BODY 约 2KB
        finally:
            server.shutdown()
            server.server_close()

    def test_retry_then_success(self):
        """前 2 次 500、第 3 次成功（retries=3），应返回最终字节。"""
        port = _free_port()
        server = HTTPServer(("127.0.0.1", port), _FlakyHandler)
        server._calls = 0
        server.fail_times = 2
        threading.Thread(target=server.serve_forever, daemon=True).start()
        try:
            url = f"http://127.0.0.1:{port}/a.png"
            raw = core.fetch_image_bytes(url, retries=3, backoff=0)
            self.assertEqual(raw, _FlakyHandler.BODY)
        finally:
            server.shutdown()
            server.server_close()


class TestParseSrcsetLargest(unittest.TestCase):
    def test_prefers_largest_width(self):
        ss = "a.jpg 320w, b.jpg 800w, c.jpg 1x"
        self.assertEqual(core.parse_srcset(ss, prefer_largest=True), ["b.jpg"])

    def test_prefers_largest_by_x(self):
        ss = "a.jpg 1x, b.jpg 2x"
        self.assertEqual(core.parse_srcset(ss, prefer_largest=True), ["b.jpg"])

    def test_all_by_default(self):
        ss = "a.jpg 320w, b.jpg 800w"
        self.assertEqual(core.parse_srcset(ss), ["a.jpg", "b.jpg"])


class TestExtractExpandedSources(unittest.TestCase):
    HTML = """
    <html><body>
      <img src="/a.jpg">
      <meta property="og:image" content="/og.jpg">
      <meta property="og:image:secure_url" content="https://x.com/og2.jpg">
      <meta name="twitter:image" content="/tw.png">
      <meta itemprop="image" content="/item.gif">
      <link rel="image_src" href="/linksrc.bmp">
      <script type="application/ld+json">
      {"@type":"ImageObject","image":"https://x.com/jsonld.webp"}
      </script>
      <svg><image href="/svg.png"/></svg>
      <video poster="/poster.jpg"></video>
      <a href="/direct.png">图</a>
      <a href="/page.html">不是图</a>
    </body></html>
    """

    def test_expanded_sources_captured(self):
        soup = BeautifulSoup(self.HTML, "html.parser")
        urls = core.extract_image_urls(soup, "https://x.com/page")
        for expected in [
            "https://x.com/og.jpg", "https://x.com/og2.jpg",
            "https://x.com/tw.png", "https://x.com/item.gif",
            "https://x.com/linksrc.bmp", "https://x.com/jsonld.webp",
            "https://x.com/svg.png", "https://x.com/poster.jpg",
            "https://x.com/direct.png", "https://x.com/a.jpg",
        ]:
            self.assertIn(expected, urls)
        # 非图片链接不应混入（受扩展名过滤）
        self.assertNotIn("https://x.com/page.html", urls)


class TestProxyRotator(unittest.TestCase):
    def test_none_when_empty(self):
        self.assertIsNone(core.ProxyRotator(None).next())
        self.assertIsNone(core.ProxyRotator("").next())
        self.assertIsNone(core.ProxyRotator([]).next())

    def test_single_returns_same(self):
        r = core.ProxyRotator("http://p1:8080")
        for _ in range(5):
            self.assertEqual(
                r.next(), {"http": "http://p1:8080", "https": "http://p1:8080"}
            )

    def test_rotation_over_list(self):
        r = core.ProxyRotator(["http://a:1", "http://b:2", "http://c:3"])
        seen = {r.next()["http"] for _ in range(30)}
        self.assertTrue({"http://a:1", "http://b:2", "http://c:3"}.issubset(seen))

    def test_failure_cooldown_skips(self):
        r = core.ProxyRotator(["http://a:1", "http://b:2"], cooldown=100)
        r.report_failure({"http": "http://a:1", "https": "http://a:1"})
        for _ in range(10):
            self.assertEqual(r.next()["http"], "http://b:2")


class TestRobotsChecker(unittest.TestCase):
    def test_fail_open_when_unreachable(self):
        c = core.RobotsChecker()
        c._parser_for = lambda url: None  # 模拟 robots.txt 获取失败
        self.assertTrue(c.can_fetch("https://example.com/x.jpg"))

    def test_respects_parser(self):
        c = core.RobotsChecker()

        class Deny:
            def can_fetch(self, ua, url):
                return False

        c._cache["example.com"] = Deny()
        self.assertFalse(c.can_fetch("https://example.com/x.jpg"))

        class Allow:
            def can_fetch(self, ua, url):
                return True

        c._cache["ok.com"] = Allow()
        self.assertTrue(c.can_fetch("https://ok.com/x.jpg"))


class TestLooksBlocked(unittest.TestCase):
    def test_positive_markers(self):
        for h in ["<title>Access Denied</title>", "verify you are human",
                  "请先验证", "unusual traffic from your network"]:
            self.assertTrue(core.looks_blocked(h))

    def test_negative(self):
        self.assertFalse(core.looks_blocked("<html><body>hello</body></html>"))
        self.assertFalse(core.looks_blocked(""))


class TestBuildSession(unittest.TestCase):
    def test_returns_session_with_adapters(self):
        s = core.build_session()
        self.assertIsInstance(s, requests.Session)
        self.assertIn("http://", s.adapters)
        self.assertIn("https://", s.adapters)

    def test_applies_proxy(self):
        s = core.build_session(proxies={"http": "http://p:1", "https": "http://p:1"})
        self.assertEqual(s.proxies.get("http"), "http://p:1")


class TestSniffAndMagic(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def _write(self, name, head):
        p = os.path.join(self.tmp, name)
        with open(p, "wb") as f:
            f.write(head + b"\x00" * 10)
        return p

    def test_sniff_png(self):
        self.assertEqual(core.sniff_image_ext(self._write("x", b"\x89PNG\r\n\x1a\n")), ".png")

    def test_sniff_webp(self):
        self.assertEqual(
            core.sniff_image_ext(self._write("x", b"RIFF\x00\x00\x00\x00WEBP")), ".webp"
        )

    def test_sniff_avif(self):
        self.assertEqual(
            core.sniff_image_ext(self._write("x", b"\x00\x00\x00\x20ftypavif")), ".avif"
        )

    def test_ensure_ext_renames_when_mismatch(self):
        p = self._write("photo.png", b"RIFF\x00\x00\x00\x00WEBP")  # 自称 png 实为 webp
        new = core.ensure_ext_by_magic(p, "https://x.com/photo.png")
        self.assertTrue(new.endswith(".webp"))
        self.assertTrue(os.path.exists(new))
        self.assertFalse(os.path.exists(p))

    def test_ensure_ext_no_change_when_match(self):
        p = self._write("photo.png", b"\x89PNG\r\n\x1a\n")
        self.assertEqual(core.ensure_ext_by_magic(p, "https://x.com/photo.png"), p)


class _RangeHandler(BaseHTTPRequestHandler):
    """测试断点续传用：支持 Range 请求，返回 206 + 剩余字节。"""

    BODY = b"\x89PNG\r\n\x1a\n" + bytes(i % 256 for i in range(2048))  # 2057 字节

    def do_GET(self):
        rng = self.headers.get("Range")
        if rng and rng.startswith("bytes="):
            start = int(rng[6:].split("-")[0])
            chunk = self.BODY[start:]
            self.send_response(206)
            self.send_header("Content-Type", "image/png")
            self.send_header("Content-Length", str(len(chunk)))
            self.send_header(
                "Content-Range", f"bytes {start}-{len(self.BODY) - 1}/{len(self.BODY)}"
            )
            self.end_headers()
            self.wfile.write(chunk)
        else:
            self.send_response(200)
            self.send_header("Content-Type", "image/png")
            self.send_header("Content-Length", str(len(self.BODY)))
            self.end_headers()
            self.wfile.write(self.BODY)

    def log_message(self, *args):
        pass


class TestResumeDownload(unittest.TestCase):
    def test_resume_appends_remaining(self):
        port = _free_port()
        server = HTTPServer(("127.0.0.1", port), _RangeHandler)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        tmp = tempfile.mkdtemp()
        try:
            url = f"http://127.0.0.1:{port}/a.png"
            fp = os.path.join(tmp, "a.png")
            half = len(_RangeHandler.BODY) // 2
            with open(fp, "wb") as f:
                f.write(_RangeHandler.BODY[:half])  # 预置半截，模拟中断后的部分文件
            written = core.download_image(url, fp, resume=True)
            with open(fp, "rb") as f:
                data = f.read()
            self.assertEqual(data, _RangeHandler.BODY)
            self.assertEqual(written, len(_RangeHandler.BODY) - half)
        finally:
            server.shutdown()
            server.server_close()
            shutil.rmtree(tmp, ignore_errors=True)


# ---------------------------------------------------------------------------
# 失败 / 中断分支补充测试（Tessa）
# 覆盖 download_image / fetch_image_bytes 的限流(Content-Length/流式)、
# 非图片类型拒绝、中途 InterruptedError、重试耗尽、resume 200 回退、
# RobotsChecker 真实解析与 fail-open、sniff GIF/BMP/ICO/SVG、
# 以及 make_request_headers 的 Referer 分支。
# 新增 handler 以 _Xxx 前缀命名，避免与上方已有 handler 冲突。
# ---------------------------------------------------------------------------

class _TooLargeContentLengthHandler(BaseHTTPRequestHandler):
    """200 image/png，但 Content-Length 远大于真实体积（触发 max_bytes 中止）。"""

    BODY = b"\x89PNG\r\n\x1a\n" + b"\x00" * 64

    def do_GET(self):
        self.send_response(200)
        self.send_header("Content-Type", "image/png")
        self.send_header("Content-Length", "999999999")  # 远大于真实 BODY
        self.end_headers()
        self.wfile.write(self.BODY)

    def log_message(self, *args):
        pass


class _NonImageHandler(BaseHTTPRequestHandler):
    """200 但 Content-Type 非 image（HTML），用于触发类型拒绝。"""

    BODY = b"<html><body>not an image</body></html>"

    def do_GET(self):
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(self.BODY)))
        self.end_headers()
        self.wfile.write(self.BODY)

    def log_message(self, *args):
        pass


class _NoRangeSupportHandler(BaseHTTPRequestHandler):
    """模拟不支持 Range 的服务器：无论是否带 Range 头都返回 200 + 全量。"""

    BODY = b"\x89PNG\r\n\x1a\n" + bytes(i % 256 for i in range(2048))  # 2056 字节

    def do_GET(self):
        self.send_response(200)
        self.send_header("Content-Type", "image/png")
        self.send_header("Content-Length", str(len(self.BODY)))
        self.end_headers()
        self.wfile.write(self.BODY)

    def log_message(self, *args):
        pass


class _BigNoContentLengthHandler(BaseHTTPRequestHandler):
    """200 image/png，但不带 Content-Length，且真实体积远超默认 max_bytes。
    用于验证 download_image / fetch_image_bytes 的流式 max_bytes 守护：循环内累计
    超上限必须抛 ValueError 中止。"""

    BODY = b"\x89PNG\r\n\x1a\n" + b"\x00" * 6000  # 6008 字节

    def do_GET(self):
        self.send_response(200)
        self.send_header("Content-Type", "image/png")
        # 故意不发送 Content-Length
        self.end_headers()
        self.wfile.write(self.BODY)

    def log_message(self, *args):
        pass


class _RobotsHandler(BaseHTTPRequestHandler):
    """同时提供 robots.txt 与目标资源，供 RobotsChecker 真实抓取并解析。"""

    ROBOTS = "User-agent: *\nDisallow: /private/\n"
    BODY = b"\x89PNG\r\n\x1a\n" + b"\x00" * 64

    def do_GET(self):
        if self.path == "/robots.txt":
            body = self.ROBOTS.encode()
            self.send_response(200)
            self.send_header("Content-Type", "text/plain")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return
        self.send_response(200)
        self.send_header("Content-Type", "image/png")
        self.send_header("Content-Length", str(len(self.BODY)))
        self.end_headers()
        self.wfile.write(self.BODY)

    def log_message(self, *args):
        pass


class TestDownloadImageFailures(unittest.TestCase):
    """download_image 的失败/中断分支（限流、类型拒绝、重试耗尽、中断、resume 回退）。"""

    def _start(self, handler):
        port = _free_port()
        server = HTTPServer(("127.0.0.1", port), handler)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        return server, port

    def test_content_length_exceeds_max_bytes_raises(self):
        """Content-Length 超过 max_bytes 时中止并抛 ValueError，且不落盘（crawler_core:567-568）。"""
        server, port = self._start(_TooLargeContentLengthHandler)
        tmp = tempfile.mkdtemp()
        try:
            url = f"http://127.0.0.1:{port}/a.png"
            fp = os.path.join(tmp, "a.png")
            with self.assertRaises(ValueError):
                core.download_image(url, fp, max_bytes=100)
            self.assertFalse(os.path.exists(fp), "超限时不应落盘")
        finally:
            server.shutdown()
            server.server_close()
            shutil.rmtree(tmp, ignore_errors=True)

    def test_non_image_content_type_rejected(self):
        """Content-Type 非 image 且 URL 无图片扩展名时被拒绝且不落盘（crawler_core:569-570）。"""
        server, port = self._start(_NonImageHandler)
        tmp = tempfile.mkdtemp()
        try:
            url = f"http://127.0.0.1:{port}/resource"  # 无图片扩展名
            fp = os.path.join(tmp, "out.bin")
            with self.assertRaises(ValueError):
                core.download_image(url, fp)
            self.assertFalse(os.path.exists(fp), "非图片类型不应落盘")
        finally:
            server.shutdown()
            server.server_close()
            shutil.rmtree(tmp, ignore_errors=True)

    def test_retry_exhausted_raises(self):
        """连续 500 且重试耗尽后抛出最后的 RequestException，不落盘（crawler_core:588-590）。"""
        server, port = self._start(_FlakyHandler)
        server._calls = 0
        server.fail_times = 999  # 永远返回 500
        tmp = tempfile.mkdtemp()
        try:
            url = f"http://127.0.0.1:{port}/a.png"
            fp = os.path.join(tmp, "a.png")
            with self.assertRaises(requests.exceptions.RequestException):
                core.download_image(url, fp, retries=3, backoff=0)
            self.assertFalse(os.path.exists(fp))
        finally:
            server.shutdown()
            server.server_close()
            shutil.rmtree(tmp, ignore_errors=True)

    def test_stop_mid_stream_raises_interrupted(self):
        """流式循环内触发 InterruptedError（模拟用户停止），正确向上传播（crawler_core:574-575）。"""
        server, port = self._start(_FakeImageHandler)
        tmp = tempfile.mkdtemp()
        try:
            url = f"http://127.0.0.1:{port}/a.png"
            fp = os.path.join(tmp, "a.png")
            state = {"n": 0}

            def stop_check():
                state["n"] += 1
                return state["n"] >= 2  # 请求前第 1 次 False，首个分块时 True

            with self.assertRaises(InterruptedError):
                core.download_image(url, fp, stop_check=stop_check, chunk_size=256)
        finally:
            server.shutdown()
            server.server_close()
            shutil.rmtree(tmp, ignore_errors=True)

    def test_resume_200_fallback_rewrites_from_start(self):
        """resume 时服务端返回 200（不支持 Range）应回退为整文件重写（crawler_core:561-563）。"""
        server, port = self._start(_NoRangeSupportHandler)
        tmp = tempfile.mkdtemp()
        try:
            url = f"http://127.0.0.1:{port}/a.png"
            fp = os.path.join(tmp, "a.png")
            half = len(_NoRangeSupportHandler.BODY) // 2
            with open(fp, "wb") as f:
                f.write(_NoRangeSupportHandler.BODY[:half])  # 预置半截，模拟中断后的部分文件
            written = core.download_image(url, fp, resume=True)
            with open(fp, "rb") as f:
                data = f.read()
            self.assertEqual(data, _NoRangeSupportHandler.BODY)
            self.assertEqual(written, len(_NoRangeSupportHandler.BODY))
        finally:
            server.shutdown()
            server.server_close()
            shutil.rmtree(tmp, ignore_errors=True)

    def test_without_content_length_exceeds_max_bytes_raises(self):
        """回归测试：download_image 对流式累计字节做 max_bytes 守护（crawler_core:571-583）。

        响应不带 Content-Length、但真实体积远超 max_bytes 时，必须在循环内抛
        ValueError 中止写盘，避免恶意/错误响应撑爆磁盘。与 fetch_image_bytes:636
        的对称守护保持一致。
        """
        server, port = self._start(_BigNoContentLengthHandler)
        tmp = tempfile.mkdtemp()
        try:
            url = f"http://127.0.0.1:{port}/a.png"
            fp = os.path.join(tmp, "a.png")
            with self.assertRaises(ValueError):
                core.download_image(url, fp, max_bytes=100)
        finally:
            server.shutdown()
            server.server_close()
            shutil.rmtree(tmp, ignore_errors=True)


class TestFetchImageBytesFailures(unittest.TestCase):
    """fetch_image_bytes 的失败/中断分支（流式超限、Content-Length 超限、中途中断）。"""

    def _start(self, handler):
        port = _free_port()
        server = HTTPServer(("127.0.0.1", port), handler)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        return server, port

    def test_content_length_exceeds_max_bytes_raises(self):
        """Content-Length 超过 max_bytes 时抛 ValueError（crawler_core:626-627）。"""
        server, port = self._start(_TooLargeContentLengthHandler)
        try:
            url = f"http://127.0.0.1:{port}/a.png"
            with self.assertRaises(ValueError):
                core.fetch_image_bytes(url, max_bytes=100)
        finally:
            server.shutdown()
            server.server_close()

    def test_stream_over_max_bytes_raises(self):
        """无 Content-Length 且流式累计超过 max_bytes 时中止（crawler_core:636-637）。"""
        server, port = self._start(_BigNoContentLengthHandler)
        try:
            url = f"http://127.0.0.1:{port}/a.png"
            with self.assertRaises(ValueError):
                core.fetch_image_bytes(url, max_bytes=100)
        finally:
            server.shutdown()
            server.server_close()

    def test_stop_mid_stream_raises_interrupted(self):
        """流式循环内触发 InterruptedError，正确向上传播（crawler_core:632-633）。"""
        server, port = self._start(_FakeImageHandler)
        try:
            url = f"http://127.0.0.1:{port}/a.png"
            state = {"n": 0}

            def stop_check():
                state["n"] += 1
                return state["n"] >= 2

            with self.assertRaises(InterruptedError):
                core.fetch_image_bytes(url, stop_check=stop_check, chunk_size=256)
        finally:
            server.shutdown()
            server.server_close()

    def test_non_image_content_type_rejected(self):
        """Content-Type 非 image 且 URL 无图片扩展名时拒绝（crawler_core:628-629）。"""
        server, port = self._start(_NonImageHandler)
        try:
            url = f"http://127.0.0.1:{port}/resource"
            with self.assertRaises(ValueError):
                core.fetch_image_bytes(url)
        finally:
            server.shutdown()
            server.server_close()

    def test_stop_before_request_raises_interrupted(self):
        """请求前 stop_check 即返回 True 时立即中断（crawler_core:616-617）。"""
        with self.assertRaises(InterruptedError):
            core.fetch_image_bytes(
                "https://x.com/a.png",
                stop_check=lambda: True,
                retries=1,
                timeout=2,
            )


class TestRobotsCheckerFailures(unittest.TestCase):
    """RobotsChecker 真实抓取解析 + 抓取/解析异常时 fail-open。"""

    def test_real_fetch_parses_and_applies_rules(self):
        """本地起服务真实抓取 robots.txt 并透传 can_fetch 规则（crawler_core:386-396,406）。"""
        server = HTTPServer(("127.0.0.1", _free_port()), _RobotsHandler)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        try:
            base = f"http://127.0.0.1:{server.server_address[1]}"
            checker = core.RobotsChecker()
            # robots.txt 含 "Disallow: /private/"
            self.assertFalse(checker.can_fetch(f"{base}/private/x.jpg"))
            self.assertTrue(checker.can_fetch(f"{base}/public/x.jpg"))
        finally:
            server.shutdown()
            server.server_close()

    def test_fail_open_when_fetch_raises(self):
        """robots.txt 抓取/解析异常时 fail-open（默认允许），不中断抓取（crawler_core:392-393）。"""
        with mock.patch.object(core, "RobotFileParser") as MockRP:
            inst = MockRP.return_value
            inst.read.side_effect = RuntimeError("network down")
            checker = core.RobotsChecker()
            self.assertTrue(checker.can_fetch("https://example.com/x.jpg"))


class TestSniffAdditionalFormats(unittest.TestCase):
    """sniff_image_ext 对 GIF/BMP/ICO/SVG 魔数的识别（crawler_core:426-439）。"""

    def setUp(self):
        self.tmp = tempfile.mkdtemp()

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def _write(self, name, head):
        p = os.path.join(self.tmp, name)
        with open(p, "wb") as f:
            f.write(head + b"\x00" * 16)
        return p

    def test_sniff_gif(self):
        self.assertEqual(core.sniff_image_ext(self._write("x", b"GIF89a")), ".gif")

    def test_sniff_bmp(self):
        self.assertEqual(core.sniff_image_ext(self._write("x", b"BM")), ".bmp")

    def test_sniff_ico(self):
        self.assertEqual(
            core.sniff_image_ext(self._write("x", b"\x00\x00\x01\x00")), ".ico"
        )

    def test_sniff_svg_xml(self):
        self.assertEqual(
            core.sniff_image_ext(self._write("x", b"<?xml version='1.0'?>")), ".svg"
        )

    def test_sniff_svg_tag(self):
        self.assertEqual(
            core.sniff_image_ext(
                self._write("x", b"<svg xmlns='http://www.w3.org/2000/svg'>")
            ),
            ".svg",
        )


class TestMakeRequestHeaders(unittest.TestCase):
    """make_request_headers 的 Referer 防盗链分支（crawler_core:105-106）。"""

    def test_referer_added_when_provided(self):
        headers = core.make_request_headers(referer="https://x.com/page")
        self.assertEqual(headers.get("Referer"), "https://x.com/page")
        self.assertIn("User-Agent", headers)
        self.assertIn("Accept", headers)

    def test_no_referer_by_default(self):
        headers = core.make_request_headers()
        self.assertNotIn("Referer", headers)

if __name__ == "__main__":
    unittest.main()
