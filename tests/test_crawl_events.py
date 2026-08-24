"""crawl_events 适配器护栏测试（tkinter-free，无 GUI / 无网络）。

覆盖 v15.0 契约：
  - GuiCrawlEvents 8 个方法各投递恰一条 (kind, payload)，形状与 app._ui_* 逐字节一致；
  - 子线程调用安全（零 Tk 访问，仅 queue.put）；
  - stats_core / crawl_events 导入不得引入 tkinter（子进程守护）；
  - CrawlEvents 为 runtime_checkable Protocol，Gui/Null 两实现均满足；
  - NullCrawlEvents 全 no-op。
"""

import os
import queue
import subprocess
import sys
import threading

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

import pytest

from crawl_events import CrawlEvents, GuiCrawlEvents, NullCrawlEvents

# (方法名, 调用参数, 期望入队元组) —— payload 形状即 v15.0 契约本体
PAYLOAD_CASES = [
    ("log", ("hello world",), ("log", "hello world")),
    ("progress", (7,), ("progress", 7)),
    ("progress_max", (42,), ("progress_max", 42)),
    ("state", ("downloading",), ("state", "downloading")),
    ("thumb", ("/tmp/img_001.jpg",), ("thumb", "/tmp/img_001.jpg")),
    ("links", (["http://a/1.jpg", "http://a/2.jpg"],), ("links", ["http://a/1.jpg", "http://a/2.jpg"])),
    ("preview", ("http://a/1.jpg", b"\x89PNG\x00raw"), ("preview", ("http://a/1.jpg", b"\x89PNG\x00raw"))),
    ("preview_progress", (3, 10, 2, 1), ("preview_progress", (3, 10, 2, 1))),
]


def _invoke_all(events):
    """按契约参数依次调用全部 8 个方法。"""
    for name, args, _ in PAYLOAD_CASES:
        getattr(events, name)(*args)


class TestGuiCrawlEventsPayloads:
    @pytest.mark.parametrize("name,args,expected", PAYLOAD_CASES, ids=[c[0] for c in PAYLOAD_CASES])
    def test_each_method_puts_exactly_one_exact_tuple(self, name, args, expected):
        q = queue.Queue()
        events = GuiCrawlEvents(q)
        assert q.qsize() == 0
        getattr(events, name)(*args)
        assert q.qsize() == 1  # 恰好一次 put
        item = q.get_nowait()
        assert item == expected
        assert type(item) is tuple and len(item) == 2
        # 嵌套 payload（preview / preview_progress）必须是 tuple 而非 list
        if name in ("preview", "preview_progress"):
            assert type(item[1]) is tuple
            assert item[1] == expected[1]

    def test_all_methods_from_worker_thread(self):
        """非主线程调用全部 8 方法：无异常、队列净增 8、内容与契约一致。"""
        q = queue.Queue()
        events = GuiCrawlEvents(q)
        errors = []

        def worker():
            try:
                _invoke_all(events)
            except Exception as exc:  # pragma: no cover - 只为捕获意外
                errors.append(exc)

        t = threading.Thread(target=worker)
        t.start()
        t.join()
        assert errors == []
        assert q.qsize() == 8
        got = [q.get_nowait() for _ in range(8)]
        assert got == [expected for _, _, expected in PAYLOAD_CASES]


class TestProtocolConformance:
    def test_gui_implementation_satisfies_protocol(self):
        assert isinstance(GuiCrawlEvents(queue.Queue()), CrawlEvents)

    def test_null_implementation_satisfies_protocol(self):
        assert isinstance(NullCrawlEvents(), CrawlEvents)

    def test_null_events_are_noop(self):
        """NullCrawlEvents 调用 8 方法后不产生任何可观测副作用（无队列可写）。"""
        events = NullCrawlEvents()
        for name, args, _ in PAYLOAD_CASES:
            assert getattr(events, name)(*args) is None


class TestTkinterFreeGuard:
    def test_import_does_not_pull_tkinter(self):
        """子进程守护：导入 crawl_events + stats_core 后 sys.modules 无 tkinter。"""
        code = (
            "import crawl_events, stats_core, sys; "
            "assert 'tkinter' not in sys.modules, 'tkinter leaked into pure modules'"
        )
        result = subprocess.run(
            [sys.executable, "-c", code],
            cwd=ROOT,
            capture_output=True,
            text=True,
        )
        assert result.returncode == 0, (
            f"pure-module import pulled tkinter or failed:\n"
            f"stdout={result.stdout}\nstderr={result.stderr}"
        )
