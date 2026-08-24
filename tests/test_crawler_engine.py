"""CrawlerEngine / CrawlPolicy / format_size 契约测试（tkinter-free，无 GUI / 无网络）。

覆盖 ADR-0010「测试建议 (a)」+ v15.1 契约 R7/R8：

  1. 入口 clear：analyze / download 首句 ``stop_event.clear()`` 生效；
  2. download finally 顺序：session.close → 持锁清 preview_cache → state("ready")
     → stop_event.clear()（四步严格有序）；
  3. preview 取消路径：break 时 ``shutdown(wait=False, cancel_futures=True)``，
     finally ``shutdown(wait=True)`` 且 ``preview_executor`` 复位 None；
  4. request_stop 两条路径（executor 为 None / 非 None）≡ 原 stop_crawl 语义；
  5. CrawlPolicy 纯函数：proxy_list / delay_range（钳负 + 有序交换）/ from_config 直投影；
  6. stats_core.format_size 与旧 StatsMixin._fmt_size 逐值等价（含委托壳）；
  7. headless 守卫：子进程导入 crawler_engine + config_schema 不得拉入 tkinter。

一律不触真网络：crawler_core 的 build_session / fetch_image_bytes / download_image
等经 **模块属性 monkeypatch** 替换（引擎侧只做模块属性访问，故补丁生效）。
"""

import os
import subprocess
import sys
import threading
from collections import OrderedDict
from concurrent.futures import Future

# 与 `python -m pytest` 从仓库根目录运行一致地把根目录加入 sys.path
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

import pytest
import requests

import crawl_orchestration
import crawler_core
import crawler_engine
from config_schema import CrawlerConfig, CrawlPolicy
from crawl_events import CrawlEvents
from crawler_engine import CrawlerEngine
from stats_core import format_size


# ============================================================ 测试替身


class RecordingEvents:
    """记录型 CrawlEvents：把 8 个方法的调用原样记入 calls，state 另记入共享时序表。"""

    def __init__(self, seq=None):
        self.calls = []
        self.seq = seq if seq is not None else []

    def _rec(self, kind, payload):
        self.calls.append((kind, payload))

    def log(self, msg):
        self._rec("log", msg)

    def progress(self, value):
        self._rec("progress", value)

    def progress_max(self, total):
        self._rec("progress_max", total)

    def state(self, name):
        self._rec("state", name)
        self.seq.append(f"state:{name}")

    def thumb(self, filepath):
        self._rec("thumb", filepath)

    def links(self, urls):
        self._rec("links", urls)

    def preview(self, url, raw):
        self._rec("preview", (url, raw))

    def preview_progress(self, done, total, ok, skip):
        self._rec("preview_progress", (done, total, ok, skip))

    # -- 查询辅助 --------------------------------------------------
    def kinds(self, kind):
        return [p for k, p in self.calls if k == kind]

    def logs(self):
        return self.kinds("log")

    def states(self):
        return self.kinds("state")


class RecordingEvent(threading.Event):
    """threading.Event 子类：把 set/clear 记入共享时序表（用于断言 finally 顺序）。"""

    def __init__(self, seq):
        super().__init__()
        self._seq = seq

    def set(self):
        self._seq.append("stop.set")
        return super().set()

    def clear(self):
        self._seq.append("stop.clear")
        return super().clear()


class RecordingLock:
    """包装 threading.Lock，记录 with 进入次数与当前持有深度。"""

    def __init__(self):
        self._lock = threading.Lock()
        self.depth = 0
        self.enters = 0

    def __enter__(self):
        self._lock.acquire()
        self.depth += 1
        self.enters += 1
        return self

    def __exit__(self, *exc):
        self.depth -= 1
        self._lock.release()
        return False

    def acquire(self, *a, **kw):
        return self._lock.acquire(*a, **kw)

    def release(self):
        return self._lock.release()


class RecordingCache(OrderedDict):
    """OrderedDict 子类：clear() 时记录「当时是否持有 preview_cache_lock」。"""

    def __init__(self, lock, seq=None, *a, **kw):
        super().__init__(*a, **kw)
        self._lock = lock
        self._seq = seq if seq is not None else []
        self.clear_locked = []

    def clear(self):
        self.clear_locked.append(self._lock.depth > 0)
        self._seq.append("cache.clear")
        return super().clear()


class FakeExecutor:
    """同步执行的 ThreadPoolExecutor 替身：记录 shutdown 的全部调用参数。"""

    instances = []

    def __init__(self, max_workers=None, **kw):
        self.max_workers = max_workers
        self.shutdown_calls = []
        self.submitted = []
        FakeExecutor.instances.append(self)

    def submit(self, fn, *a, **kw):
        self.submitted.append((fn, a, kw))
        fut = Future()
        fut.set_running_or_notify_cancel()
        try:
            fut.set_result(fn(*a, **kw))
        except BaseException as exc:  # pragma: no cover - 替身兜底
            fut.set_exception(exc)
        return fut

    def shutdown(self, wait=True, cancel_futures=False):
        self.shutdown_calls.append({"wait": wait, "cancel_futures": cancel_futures})

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.shutdown(wait=True)
        return False


class FakeResponse:
    def __init__(self, text="", raise_exc=None):
        self.text = text
        self.apparent_encoding = "utf-8"
        self.encoding = None
        self._raise_exc = raise_exc

    def raise_for_status(self):
        if self._raise_exc is not None:
            raise self._raise_exc


class FakeSession:
    """requests.Session 替身：记录 get 参数、close 记入共享时序表。"""

    def __init__(self, response=None, seq=None, get_exc=None):
        self.response = response if response is not None else FakeResponse("<html></html>")
        self.seq = seq if seq is not None else []
        self.get_calls = []
        self.closed = 0
        self._get_exc = get_exc

    def get(self, url, **kw):
        self.get_calls.append((url, kw))
        if self._get_exc is not None:
            raise self._get_exc
        return self.response

    def close(self):
        self.closed += 1
        self.seq.append("session.close")


# ============================================================ 夹具


@pytest.fixture(autouse=True)
def _reset_fake_executor():
    FakeExecutor.instances = []
    yield
    FakeExecutor.instances = []


@pytest.fixture
def seq():
    """共享时序表：记录 stop.clear / session.close / cache.clear / state:*。"""
    return []


@pytest.fixture
def events(seq):
    return RecordingEvents(seq)


@pytest.fixture
def lock():
    return RecordingLock()


@pytest.fixture
def cache(lock, seq):
    return RecordingCache(lock, seq)


@pytest.fixture
def engine(events, cache, lock, seq):
    """带全套记录型替身的引擎（stop_event 换成可记录子类）。"""
    eng = CrawlerEngine(events=events, preview_cache=cache, preview_cache_lock=lock)
    eng.stop_event = RecordingEvent(seq)
    return eng


def policy(**kw):
    """构造最小 CrawlPolicy：默认关掉代理 / UA 轮换 / robots / 延时。"""
    base = dict(
        proxy="",
        use_ua_rotation=False,
        respect_robots=False,
        resume=True,
        delay_min=0.0,
        delay_max=0.0,
        workers=2,
    )
    base.update(kw)
    return CrawlPolicy(**base)


PAGE_HTML = (
    '<html><body>'
    '<img src="http://example.com/a.jpg">'
    '<img src="http://example.com/b.png">'
    '</body></html>'
)
PAGE_URLS = ["http://example.com/a.jpg", "http://example.com/b.png"]


@pytest.fixture
def net(monkeypatch, seq):
    """把 crawler_core 的网络出口全部换成替身，返回句柄以便逐例定制。"""

    class Net:
        def __init__(self):
            self.session = FakeSession(FakeResponse(PAGE_HTML), seq)
            self.fetch_calls = []
            self.download_calls = []
            self.fetch_result = b"PREVIEWBYTES"
            self.fetch_hook = None

        def install(self):
            monkeypatch.setattr(crawler_core, "build_session",
                                lambda *a, **kw: self.session)

            def fake_fetch(url, **kw):
                self.fetch_calls.append((url, kw))
                if self.fetch_hook is not None:
                    return self.fetch_hook(url, kw)
                return self.fetch_result

            def fake_download(url, filepath, **kw):
                self.download_calls.append((url, filepath, kw))
                with open(filepath, "wb") as f:
                    f.write(b"DL")
                return 2

            monkeypatch.setattr(crawler_core, "fetch_image_bytes", fake_fetch)
            monkeypatch.setattr(crawler_core, "download_image", fake_download)
            monkeypatch.setattr(crawler_core, "ensure_ext_by_magic",
                                lambda filepath, url: filepath)
            return self

    return Net().install()


# ============================================================ 1) 入口 clear ×2


class TestEntryStopEventClear:
    """契约：analyze / download 首句 stop_event.clear()（对照 crawl.py:69 / :215）。"""

    def test_analyze_clears_stop_event_at_entry(self, engine, net, seq):
        engine.stop_event.set()
        assert engine.stop_event.is_set()
        seq.clear()

        engine.analyze("http://example.com/page", policy())

        # 入口首句即 clear：时序表第一项必须是 stop.clear
        assert seq[0] == "stop.clear"
        # 运行结束后停止信号为 False（否则下一轮预览会首轮即 break）
        assert not engine.stop_event.is_set()
        # 证明 clear 真的生效：预览全部跑完，未被残留 stop 信号截断
        assert len(net.fetch_calls) == len(PAGE_URLS)

    def test_download_clears_stop_event_at_entry(self, engine, net, seq, tmp_path):
        engine.stop_event.set()
        assert engine.stop_event.is_set()
        seq.clear()

        engine.download(PAGE_URLS, str(tmp_path), policy())

        assert seq[0] == "stop.clear"
        assert not engine.stop_event.is_set()
        # 两张都真的下载了（未被残留 stop 信号跳过）
        assert len(net.download_calls) == 2


# ============================================================ 2) download finally 顺序


class TestDownloadFinallyOrder:
    """契约：finally 四步严格有序 —— close → 持锁 clear → state(ready) → stop.clear。"""

    def test_finally_sequence_is_exact(self, engine, net, seq, cache, tmp_path):
        cache["http://example.com/a.jpg"] = b"CACHED"

        engine.download(PAGE_URLS, str(tmp_path), policy())

        assert seq == [
            "stop.clear",       # 入口首句
            "session.close",    # finally 第 1 步
            "cache.clear",      # finally 第 2 步（持锁）
            "state:ready",      # finally 第 3 步
            "stop.clear",       # finally 第 4 步（末位）
        ]

    def test_preview_cache_cleared_under_lock(self, engine, net, cache, lock, tmp_path):
        cache["http://example.com/a.jpg"] = b"CACHED"

        engine.download(PAGE_URLS, str(tmp_path), policy())

        assert len(cache) == 0                     # 缓存被清空
        assert cache.clear_locked == [True]        # 且 clear 发生在持锁期间
        assert lock.depth == 0                     # 锁已释放

    def test_state_ready_emitted_once(self, engine, net, events, tmp_path):
        engine.download(PAGE_URLS, str(tmp_path), policy())
        assert events.states() == ["ready"]

    def test_stop_event_cleared_last(self, engine, net, tmp_path):
        engine.download(PAGE_URLS, str(tmp_path), policy())
        assert not engine.stop_event.is_set()

    def test_cached_bytes_reused_instead_of_redownload(self, engine, net, cache, tmp_path):
        cache["http://example.com/a.jpg"] = b"CACHED"

        engine.download(PAGE_URLS, str(tmp_path), policy())

        # a.jpg 走缓存复用（不再调 download_image），b.png 真下载
        assert [u for u, _fp, _kw in net.download_calls] == ["http://example.com/b.png"]
        assert (tmp_path / "a.jpg").read_bytes() == b"CACHED"

    def test_progress_and_completion_log(self, engine, net, events, tmp_path):
        engine.download(PAGE_URLS, str(tmp_path), policy())

        assert events.kinds("progress_max") == [2]
        # 两个 worker 并发上报，只保证值集合为 {1,2}（顺序由线程调度决定）
        assert sorted(events.kinds("progress")) == [1, 2]
        assert any("下载完成。成功 2/2 张" in m for m in events.logs())
        assert len(events.kinds("thumb")) == 2

    def test_finally_runs_even_when_planning_raises(self, engine, net, monkeypatch,
                                                    events, seq, tmp_path):
        """异常路径同样走 finally 四步（此处触发 RequestException 分支）。"""
        boom = requests.exceptions.RequestException("boom")

        def raiser(*a, **kw):
            raise boom

        monkeypatch.setattr(crawl_orchestration, "plan_download_tasks", raiser)

        engine.download(PAGE_URLS, str(tmp_path), policy())

        assert any("网络请求错误: boom" in m for m in events.logs())
        assert seq == ["stop.clear", "session.close", "cache.clear",
                       "state:ready", "stop.clear"]

    def test_finally_runs_even_when_generic_exception(self, engine, net, monkeypatch,
                                                      events, seq, tmp_path):
        def raiser(*a, **kw):
            raise ValueError("kaboom")

        monkeypatch.setattr(crawl_orchestration, "plan_download_tasks", raiser)

        engine.download(PAGE_URLS, str(tmp_path), policy())

        assert any("发生异常: kaboom" in m for m in events.logs())
        assert seq[-4:] == ["session.close", "cache.clear", "state:ready", "stop.clear"]


# ============================================================ 3) preview break 路径


class TestPreviewBreakPath:
    """契约：停止信号命中时 shutdown(wait=False, cancel_futures=True)，
    finally 再 shutdown(wait=True) 并把 preview_executor 复位 None。"""

    @pytest.fixture
    def fake_pool(self, monkeypatch):
        monkeypatch.setattr(crawler_engine, "ThreadPoolExecutor", FakeExecutor)
        return FakeExecutor

    def test_break_triggers_cancel_then_final_shutdown(self, engine, net, fake_pool):
        # 第一张预览抓完即置位停止信号 → as_completed 首轮就 break
        def hook(url, kw):
            engine.stop_event.set()
            return b"RAW"

        net.fetch_hook = hook

        engine._fetch_previews_blocking(PAGE_URLS, net.session)

        ex = FakeExecutor.instances[-1]
        assert ex.shutdown_calls == [
            {"wait": False, "cancel_futures": True},   # break 路径：立即取消
            {"wait": True, "cancel_futures": False},   # finally：等待回收
        ]

    def test_preview_executor_reset_to_none_after_break(self, engine, net, fake_pool):
        net.fetch_hook = lambda url, kw: (engine.stop_event.set(), b"RAW")[1]

        engine._fetch_previews_blocking(PAGE_URLS, net.session)

        assert engine.preview_executor is None

    def test_executor_exposed_during_run(self, engine, net, fake_pool):
        """运行期 preview_executor 指向当前池（request_stop 据此取消）。"""
        seen = []

        def hook(url, kw):
            seen.append(engine.preview_executor)
            return b"RAW"

        net.fetch_hook = hook

        engine._fetch_previews_blocking(PAGE_URLS, net.session)

        ex = FakeExecutor.instances[-1]
        assert seen and all(s is ex for s in seen)

    def test_no_break_only_final_shutdown(self, engine, net, fake_pool):
        """未触发停止时只有 finally 一次 shutdown(wait=True)。"""
        engine._fetch_previews_blocking(PAGE_URLS, net.session)

        ex = FakeExecutor.instances[-1]
        assert ex.shutdown_calls == [{"wait": True, "cancel_futures": False}]
        assert engine.preview_executor is None

    def test_counts_and_progress_events(self, engine, net, events, fake_pool):
        ok, skip = engine._fetch_previews_blocking(PAGE_URLS, net.session)

        assert (ok, skip) == (2, 0)
        # 首帧 0/total/0/0 让进度条立即进入预览态
        assert events.kinds("preview_progress")[0] == (0, 2, 0, 0)
        assert events.kinds("preview_progress")[-1] == (2, 2, 2, 0)
        assert [u for u, _raw in events.kinds("preview")] == PAGE_URLS

    def test_fetch_failure_counted_as_skip(self, engine, net, events, fake_pool):
        def hook(url, kw):
            raise RuntimeError("fetch failed")

        net.fetch_hook = hook

        ok, skip = engine._fetch_previews_blocking(PAGE_URLS, net.session)

        assert (ok, skip) == (0, 2)
        assert events.kinds("preview") == []

    def test_preview_one_returns_early_when_stopped(self, engine, net, events):
        """_preview_one 入口守卫：停止信号已置位则直接返回，不抓取不上报。"""
        engine.stop_event.set()
        counter = crawl_orchestration.new_preview_counter()

        engine._preview_one("http://example.com/a.jpg", net.session,
                            counter, threading.Lock(), 1)

        assert net.fetch_calls == []
        assert counter == {"done": 0, "ok": 0, "skip": 0}
        assert events.calls == []

    def test_analyze_stopped_during_preview_logs_stopped_text(self, engine, net,
                                                              events, fake_pool):
        net.fetch_hook = lambda url, kw: (engine.stop_event.set(), b"RAW")[1]

        engine.analyze("http://example.com/page", policy())

        assert any("已停止预览" in m for m in events.logs())
        assert engine.preview_executor is None


# ============================================================ 4) request_stop 两条路径


class TestRequestStop:
    """契约：request_stop() ≡ 原 stop_crawl 的逻辑半边（不读任何 UI 状态）。"""

    def test_no_executor_does_not_raise_and_sets_stop(self, engine):
        assert engine.preview_executor is None

        engine.request_stop()  # 不得抛异常

        assert engine.stop_event.is_set()

    def test_with_executor_sets_stop_and_cancels_once(self, engine):
        fake = FakeExecutor()
        engine.preview_executor = fake

        engine.request_stop()

        assert engine.stop_event.is_set()
        assert fake.shutdown_calls == [{"wait": False, "cancel_futures": True}]

    def test_executor_shutdown_exception_is_swallowed(self, engine):
        class ExplodingExecutor:
            def shutdown(self, **kw):
                raise RuntimeError("already shut down")

        engine.preview_executor = ExplodingExecutor()

        engine.request_stop()  # 吞异常，不得向上抛

        assert engine.stop_event.is_set()

    def test_idempotent(self, engine):
        fake = FakeExecutor()
        engine.preview_executor = fake

        engine.request_stop()
        engine.request_stop()

        assert engine.stop_event.is_set()
        assert len(fake.shutdown_calls) == 2
        assert all(c == {"wait": False, "cancel_futures": True}
                   for c in fake.shutdown_calls)


# ============================================================ analyze 分支补全


class TestAnalyzeBranches:
    def test_robots_forbidden_skips_and_goes_idle(self, engine, net, events, monkeypatch):
        class DenyChecker:
            def can_fetch(self, url):
                return False

        monkeypatch.setattr(crawler_core, "RobotsChecker", DenyChecker)

        engine.analyze("http://example.com/page", policy(respect_robots=True))

        assert any("robots.txt 禁止抓取该页面" in m for m in events.logs())
        assert events.states() == ["idle"]
        assert net.session.get_calls == []      # 未发起页面请求
        assert net.session.closed == 1          # finally 仍关闭 session

    def test_no_images_found_goes_idle(self, engine, net, events):
        net.session.response = FakeResponse("<html><body>no images</body></html>")

        engine.analyze("http://example.com/page", policy())

        assert any("未找到任何图片链接。" == m for m in events.logs())
        assert events.states() == ["idle"]

    def test_blocked_page_emits_warning(self, engine, net, events, monkeypatch):
        monkeypatch.setattr(crawl_orchestration, "parse_page_images",
                            lambda html, base: (PAGE_URLS, True))

        engine.analyze("http://example.com/page", policy())

        assert any("疑似被反爬拦截" in m for m in events.logs())

    def test_happy_path_events_and_states(self, engine, net, events, cache):
        engine.analyze("http://example.com/page", policy())

        assert events.kinds("links") == [PAGE_URLS]
        assert events.states() == ["previewing", "ready"]
        assert any("发现 2 张图片" in m for m in events.logs())
        assert any("预览完成（已生成 2 张 · 跳过 0 张）" in m for m in events.logs())
        # 分析开始时清空上一轮预览缓存（持锁）
        assert cache.clear_locked == [True]

    def test_request_exception_logs_and_idles(self, engine, net, events, monkeypatch):
        boom = requests.exceptions.RequestException("net down")
        monkeypatch.setattr(crawler_core, "build_session",
                            lambda *a, **kw: FakeSession(get_exc=boom))

        engine.analyze("http://example.com/page", policy())

        assert any("网络请求错误: net down" in m for m in events.logs())
        assert events.states() == ["idle"]

    def test_generic_exception_logs_and_idles(self, engine, net, events, monkeypatch):
        monkeypatch.setattr(crawl_orchestration, "parse_page_images",
                            lambda html, base: (_ for _ in ()).throw(ValueError("bad html")))

        engine.analyze("http://example.com/page", policy())

        assert any("发生异常: bad html" in m for m in events.logs())
        assert events.states() == ["idle"]

    def test_proxy_and_ua_rotation_paths(self, engine, net, events, monkeypatch):
        """代理池 + UA 轮换分支：ProxyRotator 被构造并逐次取值。"""
        rotated = []

        class FakeRotator:
            def __init__(self, proxies):
                rotated.append(list(proxies))

            def next(self):
                return {"http": "http://p1"}

        monkeypatch.setattr(crawler_core, "ProxyRotator", FakeRotator)

        engine.analyze("http://example.com/page",
                       policy(proxy="http://p1,http://p2", use_ua_rotation=True))

        assert rotated == [["http://p1", "http://p2"]]
        assert net.session.get_calls[0][1]["proxies"] == {"http": "http://p1"}
        assert events.states() == ["previewing", "ready"]

    def test_session_always_closed(self, engine, net):
        engine.analyze("http://example.com/page", policy())
        assert net.session.closed == 1


# ============================================================ download 分支补全


class TestDownloadBranches:
    def test_robots_forbidden_image_is_skipped(self, engine, net, events,
                                               monkeypatch, tmp_path):
        class DenyChecker:
            def can_fetch(self, url):
                return False

        monkeypatch.setattr(crawler_core, "RobotsChecker", DenyChecker)

        engine.download(PAGE_URLS, str(tmp_path), policy(respect_robots=True))

        assert sum("robots.txt 禁止: 跳过" in m for m in events.logs()) == 2
        assert net.download_calls == []
        assert any("成功 0/2 张" in m for m in events.logs())

    def test_interrupted_error_logs_stopped_for_that_image(self, engine, net,
                                                           events, monkeypatch, tmp_path):
        def raiser(url, filepath, **kw):
            raise InterruptedError()

        monkeypatch.setattr(crawler_core, "download_image", raiser)

        engine.download(["http://example.com/a.jpg"], str(tmp_path), policy())

        assert any("已停止: a.jpg" in m for m in events.logs())

    def test_single_image_failure_is_isolated(self, engine, net, events,
                                              monkeypatch, tmp_path):
        real_urls = PAGE_URLS

        def flaky(url, filepath, **kw):
            if url.endswith("a.jpg"):
                raise RuntimeError("boom")
            with open(filepath, "wb") as f:
                f.write(b"OK")
            return 2

        monkeypatch.setattr(crawler_core, "download_image", flaky)

        engine.download(real_urls, str(tmp_path), policy())

        assert any("失败: a.jpg - boom" in m for m in events.logs())
        assert any("成功 1/2 张" in m for m in events.logs())

    def test_stopped_mid_download_logs_stopped_summary(self, engine, net,
                                                       monkeypatch, events, tmp_path):
        def stopping(url, filepath, **kw):
            with open(filepath, "wb") as f:
                f.write(b"OK")
            engine.stop_event.set()
            return 2

        monkeypatch.setattr(crawler_core, "download_image", stopping)

        engine.download(PAGE_URLS, str(tmp_path), policy(workers=1))

        assert any(m.startswith("已停止。成功") for m in events.logs())
        # finally 末位仍把停止信号复位，避免下一轮首轮即 break
        assert not engine.stop_event.is_set()

    def test_delay_branch_executes(self, engine, net, monkeypatch, tmp_path):
        slept = []
        monkeypatch.setattr(crawler_engine.time, "sleep", lambda s: slept.append(s))

        engine.download(PAGE_URLS, str(tmp_path),
                        policy(delay_min=0.1, delay_max=0.2, workers=1))

        assert len(slept) == 2
        assert all(0.1 <= s <= 0.2 for s in slept)

    def test_resume_false_uses_unique_filenames(self, engine, net, tmp_path):
        (tmp_path / "a.jpg").write_bytes(b"EXISTING")

        engine.download(["http://example.com/a.jpg"], str(tmp_path),
                        policy(resume=False))

        # 不覆盖既有文件：去重重编号
        assert (tmp_path / "a.jpg").read_bytes() == b"EXISTING"
        assert len(net.download_calls) == 1
        assert os.path.basename(net.download_calls[0][1]) != "a.jpg"

    def test_proxy_rotation_in_download(self, engine, net, monkeypatch, tmp_path):
        class FakeRotator:
            def __init__(self, proxies):
                self.proxies = list(proxies)

            def next(self):
                return {"http": "http://p"}

        monkeypatch.setattr(crawler_core, "ProxyRotator", FakeRotator)

        engine.download(["http://example.com/a.jpg"], str(tmp_path),
                        policy(proxy="http://p", use_ua_rotation=True))

        assert net.download_calls[0][2]["proxies"] == {"http": "http://p"}

    def test_accumulator_snapshot_totals(self, engine, net, tmp_path):
        engine.download(PAGE_URLS, str(tmp_path), policy())

        snap = engine.accumulator.snapshot()
        assert snap.total == 2
        assert snap.success == 2
        assert snap.completed == 2
        assert snap.bytes_total == 4  # 每张 b"DL" = 2 字节


# ============================================================ 构造契约


class TestEngineConstruction:
    def test_defaults_are_self_provisioned(self):
        eng = CrawlerEngine()
        assert isinstance(eng.events, CrawlEvents)
        assert isinstance(eng.preview_cache, OrderedDict)
        assert eng.preview_cache_lock is not None
        assert isinstance(eng.stop_event, threading.Event)
        assert not eng.stop_event.is_set()
        assert eng.preview_executor is None
        assert eng.accumulator is not None

    def test_injected_collaborators_are_kept_by_reference(self, events, cache, lock):
        eng = CrawlerEngine(events=events, preview_cache=cache, preview_cache_lock=lock)
        assert eng.events is events
        assert eng.preview_cache is cache
        assert eng.preview_cache_lock is lock

    def test_null_events_engine_runs_headless(self, net, tmp_path):
        """无 events 注入（NullCrawlEvents）也能跑通全流程，不抛异常。"""
        eng = CrawlerEngine()
        eng.analyze("http://example.com/page", policy())
        eng.download(PAGE_URLS, str(tmp_path), policy())
        assert not eng.stop_event.is_set()


# ============================================================ 5) CrawlPolicy 纯函数


class TestCrawlPolicyProxyList:
    @pytest.mark.parametrize("raw,expected", [
        ("a, ,b", ["a", "b"]),           # 纯空白项被过滤
        ("", []),                        # "".split(",") == [""] → "" 判假被过滤
        ("http://p1", ["http://p1"]),
        ("http://p1,http://p2", ["http://p1", "http://p2"]),
        ("  ,  ,  ", []),                # 全空白 → 空列表
        ("a,,b", ["a", "b"]),            # 连续逗号产生的空串被过滤
        (" a ,b", [" a ", "b"]),         # 非空元素保留原前后空白（不 strip）
        ("a, b ,c", ["a", " b ", "c"]),  # 同上
    ])
    def test_proxy_list_cases(self, raw, expected):
        assert CrawlPolicy(proxy=raw).proxy_list() == expected

    def test_proxy_list_does_not_strip_elements(self):
        """逐字节复刻原 crawl.py：只过滤、不 strip 元素本身。"""
        assert CrawlPolicy(proxy="a, ,b").proxy_list() == ["a", "b"]
        assert CrawlPolicy(proxy=" a ,b").proxy_list() == [" a ", "b"]

    def test_proxy_list_contract_from_task_spec(self):
        """契约样例：'a, ,b' 中间的纯空白项必须被剔除，剩两项。"""
        got = CrawlPolicy(proxy="a, ,b").proxy_list()
        assert len(got) == 2
        assert [p.strip() for p in got] == ["a", "b"]


class TestCrawlPolicyDelayRange:
    @pytest.mark.parametrize("lo,hi,expected", [
        (0.0, 0.5, (0.0, 0.5)),          # 常规
        (-1.0, 0.5, (0.0, 0.5)),         # R7：负下限钳到 0.0
        (0.5, -1.0, (0.0, 0.5)),         # 负上限钳 0.0 后 lo>hi → 交换
        (0.5, 0.2, (0.2, 0.5)),          # lo>hi 互换
        (-3.0, -2.0, (0.0, 0.0)),        # 双负全钳 0
        (1.0, 1.0, (1.0, 1.0)),          # 相等不交换
        (0, 2, (0.0, 2.0)),              # int 入参 → float 出参
    ])
    def test_delay_range_cases(self, lo, hi, expected):
        assert CrawlPolicy(delay_min=lo, delay_max=hi).delay_range() == expected

    def test_delay_range_returns_floats(self):
        lo, hi = CrawlPolicy(delay_min=0, delay_max=2).delay_range()
        assert isinstance(lo, float) and isinstance(hi, float)

    def test_delay_range_accepts_numeric_strings(self):
        """float() 转换语义：数字字符串同样被接受（与旧 _read_delay_* 一致）。"""
        assert CrawlPolicy(delay_min="0.5", delay_max="0.2").delay_range() == (0.2, 0.5)


class TestCrawlPolicyFromConfig:
    def test_projects_seven_fields_verbatim(self):
        cfg = CrawlerConfig(
            url="http://x", save_dir="/tmp/x", workers=5, preview_cache=99,
            theme="dark", custom_theme={"bg": "#000"},
            proxy="http://p1,http://p2", use_ua_rotation=True,
            respect_robots=False, resume=True, delay_min=1.5, delay_max=2.5,
            geometry="800x600", paned_ratio=0.42,
        )

        pol = CrawlPolicy.from_config(cfg)

        assert pol.proxy == "http://p1,http://p2"
        assert pol.use_ua_rotation is True
        assert pol.respect_robots is False
        assert pol.resume is True
        assert pol.delay_min == 1.5
        assert pol.delay_max == 2.5
        assert pol.workers == 5

    def test_projection_is_exactly_seven_fields(self):
        from dataclasses import fields
        names = {f.name for f in fields(CrawlPolicy)}
        assert names == {"proxy", "use_ua_rotation", "respect_robots", "resume",
                         "delay_min", "delay_max", "workers"}

    def test_defaults_match_constants(self):
        import constants
        pol = CrawlPolicy()
        assert pol.proxy == constants.PROXY
        assert pol.use_ua_rotation == constants.USE_UA_ROTATION
        assert pol.respect_robots == constants.RESPECT_ROBOTS
        assert pol.resume == constants.RESUME
        assert pol.delay_min == constants.DELAY_MIN
        assert pol.delay_max == constants.DELAY_MAX
        assert pol.workers == constants.MAX_WORKERS

    def test_from_config_of_default_config_equals_default_policy(self):
        assert CrawlPolicy.from_config(CrawlerConfig()) == CrawlPolicy()

    def test_policy_is_frozen(self):
        pol = CrawlPolicy()
        with pytest.raises(Exception):
            pol.workers = 99


# ============================================================ 6) format_size 等价


def _legacy_fmt_size(n):
    """v15.0 之前 StatsMixin._fmt_size 的原实现（等价基准，勿改）。"""
    n = float(n)
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if n < 1024:
            return f"{n:.1f} {unit}"
        n /= 1024
    return f"{n:.1f} TB"


SIZE_CASES = [0, 1, 512, 1023, 1024, 1025, 1536, 1048575, 1048576,
              1073741824, 1099511627776, 1125899906842624, 10 ** 18]


class TestFormatSize:
    @pytest.mark.parametrize("n", SIZE_CASES)
    def test_matches_legacy_implementation(self, n):
        assert format_size(n) == _legacy_fmt_size(n)

    @pytest.mark.parametrize("n,expected", [
        (0, "0.0 B"),
        (1023, "1023.0 B"),
        (1024, "1.0 KB"),
        (1048576, "1.0 MB"),
        (1073741824, "1.0 GB"),
        (1099511627776, "1.0 TB"),
    ])
    def test_known_boundaries(self, n, expected):
        assert format_size(n) == expected

    def test_petabyte_overflow_stays_tb(self):
        assert format_size(1024 ** 5).endswith(" TB")

    def test_accepts_float_and_int(self):
        assert format_size(1536) == format_size(1536.0) == "1.5 KB"

    @pytest.mark.parametrize("n", SIZE_CASES)
    def test_stats_mixin_delegates_unchanged(self, n):
        """委托壳 StatsMixin._fmt_size 行为与 stats_core.format_size 逐值一致。"""
        from stats import StatsMixin
        assert StatsMixin._fmt_size(n) == format_size(n)


# ============================================================ 7) headless 守卫


class TestTkinterFreeGuard:
    def test_engine_and_schema_import_without_tkinter(self):
        """子进程守护：导入 crawler_engine + config_schema 后 sys.modules 无 tkinter。"""
        code = (
            "import crawler_engine, config_schema, sys; "
            "assert 'tkinter' not in sys.modules, 'tkinter leaked into engine modules'"
        )
        result = subprocess.run(
            [sys.executable, "-c", code],
            cwd=ROOT,
            capture_output=True,
            text=True,
        )
        assert result.returncode == 0, (
            f"engine/schema import pulled tkinter or failed:\n"
            f"stdout={result.stdout}\nstderr={result.stderr}"
        )

    def test_engine_module_does_not_import_ui_modules(self):
        """引擎不得 import app / crawl / stats / config / theme（依赖方向单向化）。"""
        code = (
            "import crawler_engine, sys; "
            "forbidden = {'tkinter', 'app', 'crawl', 'stats', 'config', 'theme'}; "
            "leaked = forbidden & set(sys.modules); "
            "assert not leaked, f'engine leaked UI deps: {leaked}'"
        )
        result = subprocess.run(
            [sys.executable, "-c", code],
            cwd=ROOT,
            capture_output=True,
            text=True,
        )
        assert result.returncode == 0, (
            f"engine pulled UI modules:\nstdout={result.stdout}\nstderr={result.stderr}"
        )

    def test_engine_runs_headless_in_subprocess(self):
        """端到端 headless：子进程里构造引擎并跑 request_stop，无 UI 依赖。"""
        code = (
            "import crawler_engine, sys; "
            "e = crawler_engine.CrawlerEngine(); "
            "e.request_stop(); "
            "assert e.stop_event.is_set(); "
            "assert 'tkinter' not in sys.modules"
        )
        result = subprocess.run(
            [sys.executable, "-c", code],
            cwd=ROOT,
            capture_output=True,
            text=True,
        )
        assert result.returncode == 0, (
            f"headless engine run failed:\nstdout={result.stdout}\nstderr={result.stderr}"
        )
