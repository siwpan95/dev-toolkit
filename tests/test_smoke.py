"""启动冒烟测试：验证 ImageCrawlerApp.__init__ 不再因缺失导入 / 属性顺序崩溃。

该测试需要真实 Tk 显示环境：本地桌面直接可用；CI 用 xvfb-run 提供虚拟显示。
无显示环境下自动跳过，避免在无头沙箱中误报。
"""
import os
import sys
import tkinter as tk
import pytest


# Windows / macOS 的 Tk 不需要 DISPLAY 环境变量；Linux 无 DISPLAY 则跳过。
_SKIP_NO_DISPLAY = (sys.platform == "linux" and not os.environ.get("DISPLAY"))


@pytest.mark.skipif(_SKIP_NO_DISPLAY, reason="需要显示环境（CI 用 xvfb-run 提供虚拟显示）")
def test_app_init_smoke():
    import app as app_module

    root = tk.Tk()
    try:
        application = app_module.ImageCrawlerApp(root)
        # 关键契约：启动后共享状态必须就绪
        # （此前因缺失 OrderedDict / UI_POLL_MS 导入、geometry_default 先读后赋值而崩溃）
        assert application.root is root
        assert application.preview_cache is not None
        assert application.preview_cache_lock is not None
        assert application.engine is not None
        assert application.engine.stop_event is not None
        assert application.engine.preview_executor is None
        assert application.ui_queue is not None
        assert application.accumulator is not None
        for m in ("add_live", "record_success", "mark_completed", "snapshot"):
            assert callable(getattr(application.accumulator, m))
        assert application.crawl_events is not None
    finally:
        root.destroy()
