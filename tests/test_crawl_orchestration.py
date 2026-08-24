"""crawl_orchestration 纯函数单元测试（不依赖 tkinter / 网络 / 第三方 GUI）。

本模块由 Archie 在 D9 重构中从 CrawlMixin 抽取而来，顶层仅依赖标准库
（os / re / urllib.parse），`crawler_core` 与 `bs4` 在函数内惰性导入。
因此对 resume=True 分支、resolve_from_preview_cache、new_preview_counter、
record_preview_result 这些「纯计算 / 纯查表」函数，无需任何第三方依赖即可
单测；只有 resume=False 分支（委托 crawler_core.get_unique_filename）与
parse_page_images（委托 bs4 + crawler_core）需要爬虫依赖环境，缺失时跳过并注明。

测试风格与 test_crawler.py 保持一致：unittest.TestCase + __main__ 入口。

覆盖的纯函数：
  - plan_download_tasks(img_urls, save_dir, resume)
  - resolve_from_preview_cache(cache, url)
  - new_preview_counter()
  - record_preview_result(counter, ok)
  - parse_page_images(html, base_url)
"""

import os
import shutil
import tempfile
import unittest

import crawl_orchestration as orch

# 惰性依赖可用性探测（用于在无 bs4 / 无 crawler_core 的最小环境跳过大依赖分支）。
try:
    import crawler_core  # noqa: F401  （resume=False 去重分支需要）

    _HAVE_CRAWLER_CORE = True
except Exception:  # pragma: no cover - 仅用于最小环境降级
    _HAVE_CRAWLER_CORE = False

try:
    import bs4  # noqa: F401  （parse_page_images 需要）

    _HAVE_BS4 = True
except Exception:  # pragma: no cover - 仅用于最小环境降级
    _HAVE_BS4 = False


# 文件名非法字符全集（与 crawl_orchestration._ILLEGAL_CHAR_RE 一致）。
# 注意：其中 `/` 在 URL 中会被 path 切分、`\` 会被 urlparse 丢弃、`?` 会变成
# query，三者都无法出现在 urlparse(...) 的 basename 中；因此本单测用含
# * : " < > | 的 URL 验证「非法字符 -> _」替换规则（这些字符能保留到 basename）。
_ILLEGAL_CHARS = ['*', ':', '"', '<', '>', '|']


class TestPlanDownloadTasksResumeTrue(unittest.TestCase):
    """resume=True：使用原始文件名（经非法字符替换），完全纯计算，无 IO。"""

    def setUp(self):
        self.save_dir = tempfile.mkdtemp()

    def tearDown(self):
        shutil.rmtree(self.save_dir, ignore_errors=True)

    def test_illegal_chars_replaced(self):
        """非法字符全集 * : " < > | 被替换为 _，且扩展名保留。"""
        url = 'https://x.com/a*b:c<d>e"f|g.jpg'
        tasks = orch.plan_download_tasks([url], self.save_dir, resume=True)
        filename = os.path.basename(tasks[0][2])
        self.assertEqual(filename, "a_b_c_d_e_f_g.jpg")
        # 显式断言没有任何非法字符残留（被 _ 取代）
        for ch in _ILLEGAL_CHARS:
            self.assertNotIn(ch, filename)

    def test_empty_basename_falls_back(self):
        """URL path 为空（尾斜杠 / 无 path）时回退为 image_{idx}.jpg，且 idx 对齐。

        一次传入多个空 basename URL，验证回退文件名使用函数内部枚举的 idx
        （image_0.jpg / image_1.jpg / image_2.jpg），而非调用方下标。
        """
        urls = ["https://x.com/", "https://x.com/", "https://x.com/"]
        tasks = orch.plan_download_tasks(urls, self.save_dir, resume=True)
        self.assertEqual(
            [os.path.basename(t[2]) for t in tasks],
            ["image_0.jpg", "image_1.jpg", "image_2.jpg"],
        )

    def test_extension_preserved(self):
        """含扩展名的原始文件名保留扩展名。"""
        for url, ext in [
            ("https://x.com/photo.png", ".png"),
            ("https://x.com/album/cover.webp", ".webp"),
            ("https://x.com/a/b/c.GIF", ".GIF"),
        ]:
            tasks = orch.plan_download_tasks([url], self.save_dir, resume=True)
            self.assertTrue(os.path.basename(tasks[0][2]).endswith(ext))

    def test_order_preserved_and_idx(self):
        """返回顺序与输入一致，idx 为枚举下标。"""
        urls = [
            "https://x.com/1.png",
            "https://x.com/2.png",
            "https://x.com/3.png",
        ]
        tasks = orch.plan_download_tasks(urls, self.save_dir, resume=True)
        self.assertEqual([t[0] for t in tasks], urls)
        self.assertEqual([t[1] for t in tasks], [0, 1, 2])

    def test_tuple_shape_and_filepath_under_save_dir(self):
        """返回值是 (url, idx, filepath) 三元组且 filepath 位于 save_dir 下。"""
        urls = [
            "https://x.com/normal.jpg",
            'https://x.com/weird*b:c.jpg',
        ]
        tasks = orch.plan_download_tasks(urls, self.save_dir, resume=True)
        self.assertEqual(len(tasks), 2)
        for url, (u, idx, fp) in zip(urls, tasks):
            self.assertIsInstance(u, str)
            self.assertIsInstance(idx, int)
            self.assertIsInstance(fp, str)
            self.assertEqual(u, url)
            self.assertTrue(fp.startswith(self.save_dir), fp)
            self.assertEqual(os.path.dirname(fp), self.save_dir)


@unittest.skipUnless(
    _HAVE_CRAWLER_CORE,
    "crawler_core 不可用（无 bs4/requests），跳过 resume=False 去重分支",
)
class TestPlanDownloadTasksResumeFalse(unittest.TestCase):
    """resume=False：委托 crawler_core.get_unique_filename 做去重 + 重编号。

    该分支会读取文件系统（检测 save_dir 下同名文件），因此并非严格无 IO；
    断言其行为与直接调用 crawler_core.get_unique_filename 完全一致。
    """

    def setUp(self):
        self.save_dir = tempfile.mkdtemp()

    def tearDown(self):
        shutil.rmtree(self.save_dir, ignore_errors=True)

    def _touch(self, name):
        with open(os.path.join(self.save_dir, name), "w") as f:
            f.write("x")

    def test_dedup_suffix_matches_core(self):
        """预置同名文件后，去重后缀 _1 与 crawler_core 行为一致。"""
        import crawler_core

        self._touch("cat.jpg")
        tasks = orch.plan_download_tasks(
            ["https://x.com/cat.jpg"], self.save_dir, resume=False
        )
        filename = tasks[0][2]
        self.assertEqual(os.path.basename(filename), "cat_1.jpg")
        self.assertEqual(
            os.path.basename(filename),
            crawler_core.get_unique_filename(self.save_dir, "cat.jpg", 0),
        )

    def test_second_collision_uses_core(self):
        """再次冲突时后缀 _2 也与 crawler_core 行为一致。"""
        import crawler_core

        self._touch("cat.jpg")
        self._touch("cat_1.jpg")
        tasks = orch.plan_download_tasks(
            ["https://x.com/cat.jpg"], self.save_dir, resume=False
        )
        filename = tasks[0][2]
        self.assertEqual(os.path.basename(filename), "cat_2.jpg")
        self.assertEqual(
            os.path.basename(filename),
            crawler_core.get_unique_filename(self.save_dir, "cat.jpg", 0),
        )

    def test_non_image_url_falls_back_to_image_index(self):
        """无图片扩展名的 URL 经 get_unique_filename 回退为 image_{idx}.jpg。"""
        import crawler_core

        # 干净目录，index=0 -> image_0.jpg
        tasks = orch.plan_download_tasks(
            ["https://x.com/somepage"], self.save_dir, resume=False
        )
        filename = tasks[0][2]
        self.assertEqual(os.path.basename(filename), "image_0.jpg")
        self.assertEqual(
            os.path.basename(filename),
            crawler_core.get_unique_filename(self.save_dir, "somepage", 0),
        )

    def test_order_preserved(self):
        """resume=False 同样保持与输入一致的顺序与 idx。"""
        urls = [
            "https://x.com/a.png",
            "https://x.com/b.png",
            "https://x.com/c.png",
        ]
        tasks = orch.plan_download_tasks(urls, self.save_dir, resume=False)
        self.assertEqual([t[0] for t in tasks], urls)
        self.assertEqual([t[1] for t in tasks], [0, 1, 2])


class TestResolveFromPreviewCache(unittest.TestCase):
    """纯查表：区分「键不存在」「键存在但值为 None」「命中」三种语义。"""

    def test_hit_returns_bytes(self):
        cache = {"https://x.com/a.jpg": b"\x89PNG"}
        self.assertEqual(orch.resolve_from_preview_cache(cache, "https://x.com/a.jpg"), b"\x89PNG")

    def test_miss_returns_none_and_key_absent(self):
        """未命中（键不存在）返回 None，且调用方可凭 key 成员判定「缺缓存」。"""
        cache = {}
        self.assertIsNone(orch.resolve_from_preview_cache(cache, "https://x.com/missing.jpg"))
        self.assertNotIn("https://x.com/missing.jpg", cache)

    def test_present_but_none_returns_none_and_key_present(self):
        """键存在但值为 None 也返回 None —— 与「键不存在」返回同值但语义不同，
        调用方需用 `url in cache` 区分二者（命中真实 None 字节 vs 从未缓存）。"""
        cache = {"https://x.com/blank.jpg": None}
        self.assertIsNone(orch.resolve_from_preview_cache(cache, "https://x.com/blank.jpg"))
        self.assertIn("https://x.com/blank.jpg", cache)  # 键存在：语义区别于未命中


class TestPreviewCounter(unittest.TestCase):
    def test_new_counter_initial(self):
        self.assertEqual(orch.new_preview_counter(), {"done": 0, "ok": 0, "skip": 0})


class TestRecordPreviewResult(unittest.TestCase):
    """按单张结果累加 done/ok/skip，返回 (done, ok, skip) 且与计数 dict 同步。"""

    def test_mixed_sequence_syncs_dict(self):
        counter = orch.new_preview_counter()
        seq = [True, False, True, True, False, False]
        expected = [
            (1, 1, 0),
            (2, 1, 1),
            (3, 2, 1),
            (4, 3, 1),
            (5, 3, 2),
            (6, 3, 3),
        ]
        for flag, exp in zip(seq, expected):
            ret = orch.record_preview_result(counter, flag)
            self.assertEqual(ret, exp)
            self.assertEqual(
                ret, (counter["done"], counter["ok"], counter["skip"])
            )
        self.assertEqual(counter, {"done": 6, "ok": 3, "skip": 3})

    def test_all_ok(self):
        counter = orch.new_preview_counter()
        for _ in range(4):
            ret = orch.record_preview_result(counter, True)
        self.assertEqual(ret, (4, 4, 0))
        self.assertEqual(counter, {"done": 4, "ok": 4, "skip": 0})

    def test_all_skip(self):
        counter = orch.new_preview_counter()
        for _ in range(4):
            ret = orch.record_preview_result(counter, False)
        self.assertEqual(ret, (4, 0, 4))
        self.assertEqual(counter, {"done": 4, "ok": 0, "skip": 4})

    def test_returns_current_tuple_each_call(self):
        """每次调用返回的都是当时 counter 的当前三元组。"""
        counter = orch.new_preview_counter()
        flags = [True, False, True]
        for flag in flags:
            ret = orch.record_preview_result(counter, flag)
            self.assertEqual(ret, (counter["done"], counter["ok"], counter["skip"]))

    def test_empty_initial_no_calls_stays_zero(self):
        """初始计数器在未被累加时保持全零（供其它用例复用）。"""
        counter = orch.new_preview_counter()
        self.assertEqual(counter, {"done": 0, "ok": 0, "skip": 0})


@unittest.skipUnless(
    _HAVE_CRAWLER_CORE and _HAVE_BS4,
    "crawler_core / bs4 不可用，跳过 parse_page_images（需 bs4 解析 + crawler_core 委托）",
)
class TestParsePageImages(unittest.TestCase):
    """组合 extract_image_urls（去重 / 绝对地址）+ looks_blocked（软封锁识别）。"""

    def test_og_twitter_img_deduped_absolute(self):
        html = """
        <html><head>
          <meta property="og:image" content="https://x.com/og.jpg">
          <meta name="twitter:image" content="/tw.png">
        </head>
        <body>
          <img src="/a.jpg">
          <img src="/a.jpg">
          <img src="https://x.com/b.png">
        </body></html>
        """
        urls, blocked = orch.parse_page_images(html, "https://x.com/page")
        expected = {
            "https://x.com/og.jpg",
            "https://x.com/tw.png",
            "https://x.com/a.jpg",
            "https://x.com/b.png",
        }
        self.assertEqual(set(urls), expected)
        self.assertFalse(blocked)
        # 去重：相对链接 /a.jpg 只出现一次
        self.assertEqual(urls.count("https://x.com/a.jpg"), 1)
        # 全部为绝对地址
        self.assertTrue(all(u.startswith("http") for u in urls))

    def test_blocked_with_images(self):
        """含 人机验证 / captcha 文案时 blocked_flag=True，且图片仍正常解析返回。"""
        html = (
            '<html><body>请先完成人机验证，输入 captcha 后才能查看 '
            '<img src="/c.jpg"></body></html>'
        )
        urls, blocked = orch.parse_page_images(html, "https://x.com/p")
        self.assertTrue(blocked)
        self.assertEqual(urls, ["https://x.com/c.jpg"])

    def test_blocked_without_images(self):
        """封锁页若无图片，仍返回 ([], True)。"""
        html = "<html><body>Access Denied - captcha required</body></html>"
        urls, blocked = orch.parse_page_images(html, "https://x.com/p")
        self.assertTrue(blocked)
        self.assertEqual(urls, [])

    def test_empty_html(self):
        urls, blocked = orch.parse_page_images("", "https://x.com/")
        self.assertEqual(urls, [])
        self.assertFalse(blocked)


if __name__ == "__main__":
    unittest.main()
