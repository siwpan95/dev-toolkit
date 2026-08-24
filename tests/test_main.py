"""main.py 中“不需要 Tk 显示”的纯逻辑单元测试：主题解析、配置持久化、格式化。"""

import json
import os
import queue
import tempfile
import threading
import unittest
from collections import OrderedDict

import config
import crawler_core
import main as appmod
from crawl_events import GuiCrawlEvents
from crawler_engine import CrawlerEngine
from main import ImageCrawlerApp


class TestThemeResolution(unittest.TestCase):
    def test_resolve_maps_system_to_light_or_dark(self):
        # system 必须落到 light 或 dark，不能为 'system' 本身
        resolved = ImageCrawlerApp._resolve_theme(None, "system")
        self.assertIn(resolved, ("light", "dark"))

    def test_resolve_passthrough(self):
        self.assertEqual(ImageCrawlerApp._resolve_theme(None, "light"), "light")
        self.assertEqual(ImageCrawlerApp._resolve_theme(None, "dark"), "dark")

    def test_detect_system_dark_returns_bool(self):
        self.assertIsInstance(appmod._detect_system_dark(), bool)


class TestConfigPersistence(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self._orig = config.CONFIG_PATH
        config.CONFIG_PATH = os.path.join(self.tmp, "crawlerrc")

    def tearDown(self):
        config.CONFIG_PATH = self._orig

    def test_write_then_read_roundtrip(self):
        app = ImageCrawlerApp.__new__(ImageCrawlerApp)
        app._write_rc({"theme": "dark"})
        self.assertEqual(app._read_rc().get("theme"), "dark")

    def test_read_missing_returns_empty_dict(self):
        app = ImageCrawlerApp.__new__(ImageCrawlerApp)
        self.assertEqual(app._read_rc(), {})

    def test_unified_schema_has_all_keys(self):
        """统一配置应包含 theme/url/save_dir/workers/geometry/paned_ratio 六个字段。"""
        app = ImageCrawlerApp.__new__(ImageCrawlerApp)
        full = {
            "theme": "light",
            "url": "https://example.com/g",
            "save_dir": "D:/imgs",
            "workers": 4,
            "geometry": "1000x680+0+0",
            "paned_ratio": 0.4,
        }
        app._write_rc(full)
        self.assertEqual(app._read_rc(), full)

    def test_themes_have_all_keys(self):
        required = {
            "bg", "panel", "fg", "muted", "field",
            "btn", "btn_fg", "btn_active", "accent", "trough", "border", "danger",
        }
        for name, colors in appmod.THEMES.items():
            self.assertTrue(required.issubset(colors.keys()), f"{name} 缺少配色键")


class TestFormatters(unittest.TestCase):
    def test_fmt_size_units(self):
        self.assertEqual(ImageCrawlerApp._fmt_size(0), "0.0 B")
        self.assertEqual(ImageCrawlerApp._fmt_size(1023), "1023.0 B")
        self.assertEqual(ImageCrawlerApp._fmt_size(1024), "1.0 KB")
        self.assertEqual(ImageCrawlerApp._fmt_size(1024 * 1024), "1.0 MB")

    def test_fmt_time(self):
        self.assertEqual(ImageCrawlerApp._fmt_time(0), "00:00")
        self.assertEqual(ImageCrawlerApp._fmt_time(5), "00:05")
        self.assertEqual(ImageCrawlerApp._fmt_time(65), "01:05")
        self.assertEqual(ImageCrawlerApp._fmt_time(3661), "1:01:01")


class TestShortUrl(unittest.TestCase):
    def test_no_truncate_when_short(self):
        self.assertEqual(ImageCrawlerApp._short_url("https://x/a.png"), "https://x/a.png")

    def test_truncates_with_ellipsis(self):
        long = "https://example.com/" + "a" * 200 + ".jpg"
        out = ImageCrawlerApp._short_url(long, n=72)
        self.assertEqual(len(out), 72)
        self.assertTrue(out.endswith("…"))

    def test_none_safe(self):
        self.assertEqual(ImageCrawlerApp._short_url(None), "")


class TestPanedRatio(unittest.TestCase):
    """_get_paned_ratio 的比例计算与钳制逻辑（无需真实 Tk 显示）。"""

    def _make(self, width, sash):
        app = ImageCrawlerApp.__new__(ImageCrawlerApp)

        class FakePaned:
            def __init__(self, w, s):
                self._w = w
                self._s = s

            def winfo_width(self):
                return self._w

            def sashpos(self, _i, _p=None):
                return self._s

        app.paned = FakePaned(width, sash)
        return app

    def test_ratio_computed(self):
        app = self._make(1000, 400)
        self.assertAlmostEqual(app._get_paned_ratio(), 0.4, places=2)

    def test_clamps_low(self):
        app = self._make(1000, 10)  # 1%
        self.assertEqual(app._get_paned_ratio(), 0.15)

    def test_clamps_high(self):
        app = self._make(1000, 990)  # 99%
        self.assertEqual(app._get_paned_ratio(), 0.85)

    def test_none_when_unlaid(self):
        app = self._make(0, 0)
        self.assertIsNone(app._get_paned_ratio())


class TestPersistRcIncludesWindowState(unittest.TestCase):
    """_persist_rc 应把窗口几何与分栏比例一并写入 .crawlerrc。"""

    def test_persist_rc_has_geometry_and_ratio(self):
        app = ImageCrawlerApp.__new__(ImageCrawlerApp)
        app.current_theme = "dark"

        class FakeEntry:
            def get(self):
                return "https://example.com/x"

        class FakeVar:
            def get(self):
                return "D:/imgs"

        class FakeRoot:
            def geometry(self, g=None):
                if g is not None:
                    self._g = g
                    return None
                return "1200x700+10+20"

        class FakePaned:
            def winfo_width(self):
                return 1000

            def sashpos(self, _i, _p=None):
                return 400

        app.url_entry = FakeEntry()
        app.save_dir = FakeVar()
        app.workers_var = FakeVar()
        app.root = FakeRoot()
        app.paned = FakePaned()
        app.paned_ratio_default = 0.4
        app._custom_theme = None
        app._read_max_workers = lambda: 8
        app._write_rc = lambda d: setattr(app, "_last_rc", d)

        app._persist_rc()
        rc = app._last_rc
        self.assertEqual(rc["geometry"], "1200x700+10+20")
        self.assertAlmostEqual(rc["paned_ratio"], 0.4, places=2)
        self.assertEqual(rc["theme"], "dark")
        self.assertIsNone(rc["custom_theme"])
        self.assertEqual(rc["url"], "https://example.com/x")
        self.assertEqual(rc["save_dir"], "D:/imgs")
        self.assertEqual(rc["workers"], 8)
        # 预览缓存上限也应随统一配置写入（控件未初始化时回退默认 150）
        self.assertEqual(rc["preview_cache"], 150)


class TestCustomTheme(unittest.TestCase):
    """自定义配色的构建与解析（无需真实 Tk 显示）。"""

    def _app(self):
        app = ImageCrawlerApp.__new__(ImageCrawlerApp)
        return app

    def test_build_custom_theme_derives_missing(self):
        primary = {
            "bg": "#111111",
            "panel": "#222222",
            "fg": "#eeeeee",
            "accent": "#33aaff",
            "field": "#333333",
            "danger": "#ff0000",
        }
        full = self._app()._build_custom_theme(primary)
        required = {
            "bg", "panel", "fg", "muted", "field",
            "btn", "btn_fg", "btn_active", "accent", "trough", "border", "danger",
        }
        self.assertTrue(required.issubset(full.keys()))
        self.assertEqual(full["bg"], "#111111")
        self.assertEqual(full["accent"], "#33aaff")
        self.assertEqual(full["danger"], "#ff0000")
        # 派生键：未提供的从主色推导
        self.assertEqual(full["muted"], "#eeeeee")      # 默认 = fg
        self.assertEqual(full["btn"], "#222222")        # 默认 = panel
        self.assertEqual(full["btn_fg"], "#eeeeee")     # 默认 = fg
        self.assertEqual(full["btn_active"], "#33aaff") # 默认 = accent
        self.assertEqual(full["trough"], "#222222")     # 默认 = panel
        self.assertEqual(full["border"], "#33aaff")     # 默认 = accent

    def test_resolve_colors_custom_merges(self):
        app = self._app()
        app._custom_theme = {"bg": "#abcdef", "accent": "#123456"}
        colors = app._resolve_colors("custom")
        self.assertEqual(colors["bg"], "#abcdef")
        self.assertEqual(colors["accent"], "#123456")
        # 其余键回退到 light 基础调色板
        self.assertIn(colors["panel"], appmod.THEMES["light"].values())

    def test_resolve_colors_custom_fallback_light(self):
        app = self._app()
        app._custom_theme = None
        colors = app._resolve_colors("custom")
        self.assertEqual(colors, appmod.THEMES["light"])

    def test_resolve_colors_light_passthrough(self):
        app = self._app()
        self.assertEqual(app._resolve_colors("light"), appmod.THEMES["light"])


class TestDarken(unittest.TestCase):
    def test_darken_returns_darker(self):
        # 0.85 * 255 = 216.75 -> 216 = 0xd8
        self.assertEqual(ImageCrawlerApp._darken("#ffffff"), "#d8d8d8")

    def test_darken_partial(self):
        self.assertEqual(ImageCrawlerApp._darken("#4488cc", 0.5), "#224466")

    def test_darken_invalid_returns_input(self):
        self.assertEqual(ImageCrawlerApp._darken("nothex"), "nothex")
        self.assertEqual(ImageCrawlerApp._darken(None), None)


class TestPreviewGenSkip(unittest.TestCase):
    """预览抓取的“已生成 / 跳过”计数（用假 fetch 注入，无需网络）。

    v15.1：_fetch_previews_blocking 已迁入 CrawlerEngine（tkinter-free），
    直接构造引擎实例测试，无需再拼装 ImageCrawlerApp 替身。
    monkeypatch 依赖引擎内部以「crawler_core.fetch_image_bytes」模块属性访问。
    """

    def test_counts_ok_and_skip(self):
        orig = crawler_core.fetch_image_bytes

        def fake(url, **_kw):
            if "fail" in url:
                raise ValueError("抓取失败")
            return b"\x89PNG fake bytes"

        crawler_core.fetch_image_bytes = fake
        captured = []
        try:
            q = queue.Queue()
            eng = CrawlerEngine(events=GuiCrawlEvents(q))

            urls = ["http://x/a.png", "http://x/fail.png", "http://x/b.png"]
            ok, skip = eng._fetch_previews_blocking(urls, session=None)
            self.assertEqual(ok, 2)
            self.assertEqual(skip, 1)

            while not q.empty():
                kind, payload = q.get_nowait()
                if kind == "preview_progress":
                    captured.append(payload)
            # 末条进度消息：done==total，ok==2，skip==1
            self.assertEqual(captured[-1], (3, 3, 2, 1))
        finally:
            crawler_core.fetch_image_bytes = orig

    def test_stop_yields_partial_counts(self):
        orig = crawler_core.fetch_image_bytes

        def fake(url, **_kw):
            return b"\x89PNG"

        crawler_core.fetch_image_bytes = fake
        try:
            q = queue.Queue()
            eng = CrawlerEngine(events=GuiCrawlEvents(q))
            eng.stop_event.set()  # 已请求停止
            ok, skip = eng._fetch_previews_blocking(
                ["http://x/a.png", "http://x/b.png"], session=None
            )
            self.assertEqual(ok + skip, 0)  # 停止时 _preview_one 直接返回
        finally:
            crawler_core.fetch_image_bytes = orig


class TestOnPreviewProgress(unittest.TestCase):
    """_on_preview_progress 文案（用 Fake 控件，无需真实 Tk）。"""

    def _make(self):
        app = ImageCrawlerApp.__new__(ImageCrawlerApp)

        class FakeBar:
            def __init__(self):
                self.value = 0
                self.maximum = 0

            def __setitem__(self, key, val):
                setattr(self, key, val)

        class FakeLabel:
            def __init__(self):
                self.text = ""

            def config(self, **kw):
                self.text = kw.get("text", self.text)

        app.progress = FakeBar()
        app.percent_label = FakeLabel()
        app.stats_label = FakeLabel()
        return app

    def test_in_progress_text(self):
        app = self._make()
        app._on_preview_progress(2, 5, 1, 1)
        self.assertEqual(app.percent_label.text, "40%")
        self.assertIn("正在生成预览 2/5", app.stats_label.text)
        self.assertIn("已生成 1", app.stats_label.text)
        self.assertIn("跳过 1", app.stats_label.text)

    def test_final_text(self):
        app = self._make()
        app._on_preview_progress(3, 3, 2, 1)
        self.assertIn("预览完成", app.stats_label.text)
        self.assertIn("已生成 2", app.stats_label.text)
        self.assertIn("跳过 1", app.stats_label.text)


class TestResetPrimaryColors(unittest.TestCase):
    """自定义配色对话框的「重置为浅色/深色」逻辑（无需真实 Tk 显示）。"""

    def _primary(self):
        return {
            "bg": "#000000", "panel": "#111111", "fg": "#222222",
            "accent": "#333333", "field": "#444444", "danger": "#555555",
        }

    def _expected(self, name):
        base = appmod.THEMES[name]
        return {k: base[k] for k in self._primary()}

    def test_reset_to_light(self):
        out = ImageCrawlerApp._reset_primary_colors(self._primary(), "light")
        self.assertEqual(out, self._expected("light"))

    def test_reset_to_dark(self):
        out = ImageCrawlerApp._reset_primary_colors(self._primary(), "dark")
        self.assertEqual(out, self._expected("dark"))

    def test_unknown_name_falls_back_to_light(self):
        out = ImageCrawlerApp._reset_primary_colors(self._primary(), "nope")
        self.assertEqual(out, self._expected("light"))

    def test_only_known_keys_overwritten(self):
        primary = {"bg": "#000000", "panel": "#111111"}
        ImageCrawlerApp._reset_primary_colors(primary, "light")
        self.assertEqual(primary["bg"], appmod.THEMES["light"]["bg"])
        self.assertEqual(primary["panel"], appmod.THEMES["light"]["panel"])


class TestPreviewCacheCap(unittest.TestCase):
    """预览字节缓存应有上限，超出按 LRU 淘汰最旧项（避免大图撑爆内存）。"""

    def _make(self, cap=None):
        app = ImageCrawlerApp.__new__(ImageCrawlerApp)
        app.preview_cache = OrderedDict()
        # 运行时依赖的锁：真实 __init__ 会初始化；测试用 __new__ 绕过 __init__，
        # 需手动补齐被测试代码（_cache_preview）所依赖的共享状态。
        app.preview_cache_lock = threading.Lock()
        app.max_preview_cache = (
            cap if cap is not None else appmod.MAX_PREVIEW_CACHE
        )
        return app

    def test_stays_within_cap(self):
        app = self._make()
        for i in range(appmod.MAX_PREVIEW_CACHE + 100):
            app._cache_preview(f"u{i}", b"x")
        self.assertLessEqual(len(app.preview_cache), appmod.MAX_PREVIEW_CACHE)

    def test_most_recent_retained_oldest_evicted(self):
        app = self._make()
        n = appmod.MAX_PREVIEW_CACHE + 50
        for i in range(n):
            app._cache_preview(f"u{i}", b"x")
        self.assertIn(f"u{n - 1}", app.preview_cache)   # 最近插入仍在
        self.assertNotIn("u0", app.preview_cache)        # 最旧已被淘汰

    def test_respects_configured_cap(self):
        app = self._make(cap=50)
        for i in range(120):
            app._cache_preview(f"u{i}", b"x")
        self.assertLessEqual(len(app.preview_cache), 50)
        self.assertIn("u119", app.preview_cache)
        self.assertNotIn("u0", app.preview_cache)

    def test_duplicate_url_does_not_grow_cache(self):
        app = self._make()
        for _ in range(appmod.MAX_PREVIEW_CACHE + 20):
            app._cache_preview("same", b"x")  # 始终同一 key
        self.assertEqual(len(app.preview_cache), 1)
        self.assertIn("same", app.preview_cache)


class TestReadMaxPreviewCache(unittest.TestCase):
    """_read_max_preview_cache 读取/钳制预览缓存上限（无需真实 Tk 显示）。"""

    def _app_with_var(self, value):
        app = ImageCrawlerApp.__new__(ImageCrawlerApp)

        class FakeVar:
            def __init__(self, v):
                self._v = v

            def get(self):
                return self._v

        app.preview_cache_var = FakeVar(value)
        return app

    def test_default_when_var_missing(self):
        app = ImageCrawlerApp.__new__(ImageCrawlerApp)
        self.assertEqual(app._read_max_preview_cache(), appmod.MAX_PREVIEW_CACHE)

    def test_reads_int(self):
        app = self._app_with_var("300")
        self.assertEqual(app._read_max_preview_cache(), 300)

    def test_clamps_high(self):
        app = self._app_with_var("99999")
        self.assertEqual(
            app._read_max_preview_cache(), appmod.MAX_PREVIEW_CACHE_LIMIT
        )

    def test_clamps_low(self):
        app = self._app_with_var("1")
        self.assertEqual(app._read_max_preview_cache(), appmod.MIN_PREVIEW_CACHE)

    def test_invalid_falls_back_to_default(self):
        app = self._app_with_var("notanint")
        self.assertEqual(app._read_max_preview_cache(), appmod.MAX_PREVIEW_CACHE)


class FakeEntry:
    """最小替身：模拟 tk.Entry 的 get/delete/insert（无需真实 Tk）。"""

    def __init__(self, text=""):
        self._text = text

    def get(self):
        return self._text

    def delete(self, *a, **k):
        self._text = ""

    def insert(self, *a, text=None, **k):
        self._text = text if text is not None else (a[1] if len(a) > 1 else "")


class FakeTkVar:
    def __init__(self, value=""):
        self._value = value

    def get(self):
        return self._value

    def set(self, v):
        self._value = v


class FakeLabel:
    def __init__(self):
        self.text = None

    def config(self, **kw):
        self.text = kw.get("text")


class TestConfigExport(unittest.TestCase):
    """_build_config_dict 导出的 JSON 配置应包含预览缓存上限。"""

    def _make(self):
        app = ImageCrawlerApp.__new__(ImageCrawlerApp)
        app.url_entry = FakeEntry("https://x/a")
        app.save_dir = FakeTkVar("D:/imgs")
        app._read_max_workers = lambda: 8
        app._read_max_preview_cache = lambda: 300
        app.current_theme = "dark"
        app._custom_theme = {"bg": "#000"}
        return app

    def test_includes_preview_cache(self):
        cfg = self._make()._build_config_dict()
        self.assertEqual(cfg["preview_cache"], 300)
        self.assertEqual(cfg["workers"], 8)
        self.assertEqual(cfg["theme"], "dark")
        self.assertEqual(cfg["custom_theme"], {"bg": "#000"})
        self.assertEqual(cfg["url"], "https://x/a")
        self.assertEqual(cfg["save_dir"], "D:/imgs")

    def test_strips_url(self):
        app = self._make()
        app.url_entry = FakeEntry("  https://x/a  ")
        self.assertEqual(app._build_config_dict()["url"], "https://x/a")


class TestConfigApply(unittest.TestCase):
    """_apply_config_dict 应把配置（含预览缓存上限）写入控件与运行期状态。"""

    def _make(self):
        app = ImageCrawlerApp.__new__(ImageCrawlerApp)
        app.url_entry = FakeEntry()
        app.save_dir = FakeTkVar()
        app.dir_label = FakeLabel()
        app.workers_var = FakeTkVar()
        app.preview_cache_var = FakeTkVar()
        app.theme_var = FakeTkVar()
        app._custom_theme = None
        app.current_theme = "system"
        app.max_preview_cache = 150
        app._apply_theme = lambda t: setattr(app, "_applied_theme", t)
        return app

    def test_applies_preview_cache(self):
        app = self._make()
        app._apply_config_dict({
            "url": "https://x/b", "save_dir": "E:/p", "workers": 4,
            "preview_cache": 500, "theme": "light", "custom_theme": None,
        })
        self.assertEqual(app.preview_cache_var.get(), "500")
        self.assertEqual(app.max_preview_cache, 500)
        self.assertEqual(app.workers_var.get(), "4")
        self.assertEqual(app.theme_var.get(), appmod.THEME_LABELS["light"])
        self.assertEqual(app._applied_theme, "light")
        self.assertEqual(app.url_entry.get(), "https://x/b")
        self.assertEqual(app.save_dir.get(), "E:/p")
        self.assertEqual(app.dir_label.text, "E:/p")

    def test_clamps_preview_cache_out_of_range(self):
        app = self._make()
        app._apply_config_dict({"preview_cache": 99999})
        self.assertEqual(
            app.preview_cache_var.get(), str(appmod.MAX_PREVIEW_CACHE_LIMIT)
        )
        self.assertEqual(app.max_preview_cache, appmod.MAX_PREVIEW_CACHE_LIMIT)

    def test_missing_preview_cache_falls_back(self):
        app = self._make()
        app._apply_config_dict({})
        self.assertEqual(app.preview_cache_var.get(), str(appmod.MAX_PREVIEW_CACHE))
        self.assertEqual(app.max_preview_cache, appmod.MAX_PREVIEW_CACHE)


if __name__ == "__main__":
    unittest.main()
