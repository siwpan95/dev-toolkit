"""stats_core 纯模块单元测试（tkinter-free，无 GUI / 无网络）。

覆盖 v15.0 架构解耦契约（ADR-0010 / Archi 等价不变量）：
  - StatAccumulator 各写方法只动约定字段；
  - snapshot() 为一致的 frozen 拷贝；
  - start_run / reset 状态机；
  - 多线程并发计数无丢失、mark_completed 返回值序列无重跳；
  - compute_progress 与旧 StatsMixin 展示换算逐值等价（含 eta 不钳负）。
"""

import os
import sys
import threading

# 与 `python -m pytest` 从仓库根目录运行一致地把根目录加入 sys.path
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

import pytest

from stats_core import ProgressView, StatAccumulator, StatSnapshot, compute_progress


def _snap(**overrides):
    """构造 StatSnapshot 的便捷工厂（默认全零 / 未开跑）。"""
    base = dict(
        bytes_total=0,
        live_bytes=0,
        start=None,
        total=0,
        completed=0,
        success=0,
        active=False,
    )
    base.update(overrides)
    return StatSnapshot(**base)


# ---------------------------------------------------------------------------
# StatAccumulator：单线程语义
# ---------------------------------------------------------------------------

class TestAccumulatorBasics:
    def test_initial_state_all_zero_inactive(self):
        snap = StatAccumulator().snapshot()
        assert snap == _snap()  # 全零、start=None、active=False

    def test_add_live_only_touches_live_bytes(self):
        acc = StatAccumulator()
        before = acc.snapshot()
        acc.add_live(123)
        after = acc.snapshot()
        assert after.live_bytes == before.live_bytes + 123
        # 其余 5 个计数字段 + active 均不变
        assert after.bytes_total == before.bytes_total
        assert after.start == before.start
        assert after.total == before.total
        assert after.completed == before.completed
        assert after.success == before.success
        assert after.active == before.active

    def test_record_success_syncs_three_fields(self):
        acc = StatAccumulator()
        acc.record_success(456)
        snap = acc.snapshot()
        assert snap.success == 1
        assert snap.bytes_total == 456
        assert snap.live_bytes == 456
        assert snap.completed == 0  # completed 不由 record_success 驱动
        # 再次成功：三者继续同步
        acc.record_success(44)
        snap = acc.snapshot()
        assert (snap.success, snap.bytes_total, snap.live_bytes) == (2, 500, 500)

    def test_mark_completed_returns_new_value(self):
        acc = StatAccumulator()
        assert acc.mark_completed() == 1
        assert acc.mark_completed() == 2
        assert acc.snapshot().completed == 2

    def test_snapshot_is_frozen_and_decoupled(self):
        acc = StatAccumulator()
        acc.add_live(10)
        snap = acc.snapshot()
        # frozen dataclass：禁止改写
        with pytest.raises(Exception):
            snap.live_bytes = 999
        # 取出后继续写 accumulator，不影响已取快照
        acc.add_live(90)
        acc.record_success(5)
        acc.mark_completed()
        assert snap.live_bytes == 10
        assert snap.success == 0
        assert snap.completed == 0
        # 新快照反映新状态
        assert acc.snapshot().live_bytes == 105

    def test_start_run_and_reset_state_machine(self):
        acc = StatAccumulator()
        # 先弄脏各计数
        acc.add_live(7)
        acc.record_success(3)
        acc.mark_completed()
        acc.start_run(50, now=1234.5)
        snap = acc.snapshot()
        assert snap.start == 1234.5
        assert snap.total == 50
        assert snap.active is True
        assert (snap.bytes_total, snap.live_bytes, snap.completed, snap.success) == (0, 0, 0, 0)
        # reset：回到未开跑
        acc.reset()
        assert acc.snapshot() == _snap()

    def test_start_run_default_now_uses_wall_clock(self):
        import time

        t0 = time.time()
        acc = StatAccumulator()
        acc.start_run(1)
        snap = acc.snapshot()
        assert snap.start is not None and snap.start >= t0


# ---------------------------------------------------------------------------
# StatAccumulator：并发
# ---------------------------------------------------------------------------

class TestAccumulatorConcurrency:
    def test_concurrent_add_live_no_loss(self):
        acc = StatAccumulator()

        def worker():
            for _ in range(1000):
                acc.add_live(1)

        threads = [threading.Thread(target=worker) for _ in range(8)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        assert acc.snapshot().live_bytes == 8000

    def test_concurrent_mixed_writes_exact_counts(self):
        acc = StatAccumulator()
        n = 500

        def worker():
            for _ in range(n):
                acc.record_success(10)
                acc.mark_completed()

        threads = [threading.Thread(target=worker) for _ in range(4)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        snap = acc.snapshot()
        assert snap.success == 4 * n
        assert snap.completed == 4 * n
        assert snap.bytes_total == 4 * n * 10
        assert snap.live_bytes == 4 * n * 10

    def test_mark_completed_return_sequence_no_dup_no_gap(self):
        """锁内自增并返回 ⇒ 4×100 次调用的返回值恰为 1..400（无重复无跳号）。"""
        acc = StatAccumulator()
        results = []
        results_lock = threading.Lock()

        def worker():
            local = [acc.mark_completed() for _ in range(100)]
            with results_lock:
                results.extend(local)

        threads = [threading.Thread(target=worker) for _ in range(4)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        assert sorted(results) == list(range(1, 401))


# ---------------------------------------------------------------------------
# compute_progress：数学等价
# ---------------------------------------------------------------------------

class TestComputeProgress:
    def test_total_zero_pct_is_zero(self):
        view = compute_progress(_snap(total=0, completed=0), now=100.0)
        assert view.pct == 0.0

    def test_not_started_early_return(self):
        snap = _snap(start=None, total=10, completed=5, live_bytes=333)
        view = compute_progress(snap, now=100.0)
        assert view.has_started is False
        assert view.speed == 0.0
        assert view.eta_seconds is None
        assert view.pct == 50.0  # pct 仍按规则计算
        assert view.bytes_dl == 333

    def test_speed_from_live_bytes_over_elapsed(self):
        snap = _snap(start=0.0, live_bytes=1000, total=1)
        view = compute_progress(snap, now=10.0)
        assert view.speed == 100.0
        assert view.has_started is True

    def test_pct_and_eta_math(self):
        snap = _snap(start=0.0, total=10, completed=2, live_bytes=0)
        view = compute_progress(snap, now=10.0)
        assert view.pct == 20.0
        # rate = 2/10 = 0.2 文件/秒；剩余 8 个 ⇒ eta = 8 / 0.2 = 40s
        assert view.eta_seconds == 40.0

    def test_eta_none_when_no_completed(self):
        snap = _snap(start=0.0, total=10, completed=0, live_bytes=100)
        assert compute_progress(snap, now=10.0).eta_seconds is None

    def test_eta_and_speed_when_elapsed_not_positive(self):
        snap = _snap(start=10.0, total=10, completed=5, live_bytes=100)
        view = compute_progress(snap, now=10.0)  # elapsed == 0
        assert view.eta_seconds is None
        assert view.speed == 0.0

    def test_bytes_dl_uses_live_bytes_not_bytes_total(self):
        snap = _snap(start=0.0, bytes_total=111, live_bytes=222, total=1)
        assert compute_progress(snap, now=1.0).bytes_dl == 222

    def test_eta_negative_not_clamped(self):
        """completed > total 的极端：eta 为负，交由 _fmt_time 钳制，此处不钳。"""
        snap = _snap(start=0.0, total=10, completed=12)
        view = compute_progress(snap, now=10.0)
        assert view.eta_seconds is not None and view.eta_seconds < 0

    def test_view_carries_total_and_completed(self):
        snap = _snap(start=0.0, total=10, completed=3)
        view = compute_progress(snap, now=5.0)
        assert (view.total, view.completed) == (10, 3)
        assert isinstance(view, ProgressView)

    def test_default_now_uses_wall_clock(self):
        import time

        snap = _snap(start=time.time() - 10.0, live_bytes=1000, total=1)
        view = compute_progress(snap)  # now 缺省 → time.time()
        assert view.speed > 0.0
