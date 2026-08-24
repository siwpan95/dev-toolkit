"""运行期下载统计的纯逻辑内核（tkinter-free）。

本模块刻意不依赖 tkinter / app / crawl，任何 headless 场景（纯逻辑单测、CLI、
未来的无界面运行器）都可直接使用：

  - ``StatAccumulator``：线程安全的计数器，封装 6 个运行期字段
    （bytes/live_bytes/start/total/completed/success）及其互斥保护，
    由下载 worker（子线程）写、展示层（主线程）读。
  - ``compute_progress``：纯函数，把一份 ``StatSnapshot`` 换算成可直接渲染的
    ``ProgressView``（百分比 / 速度 / ETA），不做任何 I/O、不碰控件。

设计约束（不可回退）：
  - 所有写操作与 ``snapshot()`` 均在同一把内部锁下完成，快照是一致拷贝；
  - ``mark_completed()`` 在锁内自增并返回新值，避免「自增后再读」的竞态；
  - ``compute_progress`` 不对 eta_seconds 做负数钳制——格式化层
    （``StatsMixin._fmt_time``）已有既定的钳制逻辑，此处不重复且不抢占。
"""

import threading
import time
from dataclasses import dataclass


@dataclass(frozen=True)
class StatSnapshot:
    """某一瞬间的计数一致拷贝（不可变，可安全跨线程传递）。

    bytes_total : 准确已下载字节（仅成功落盘才累加，用于最终汇总）
    live_bytes  : 实时瞬时字节（逐块回调累加，允许重试造成的轻微误差，仅供显示）
    start       : 本轮开始时间戳；None 表示尚未开跑
    total       : 本轮图片总数
    completed   : 已完成数（成功 + 失败 + 跳过）
    success     : 成功数
    active      : 是否处于「已发起过一轮下载且未被 reset」的状态
    """

    bytes_total: int
    live_bytes: int
    start: float | None
    total: int
    completed: int
    success: int
    active: bool


@dataclass(frozen=True)
class ProgressView:
    """展示层可直接渲染的进度视图（已完成全部换算，不含格式化）。

    pct         : 完成百分比（0~100）；total==0 时为 0.0
    speed       : 平均速度（字节/秒）
    eta_seconds : 预计剩余秒数；无法估算时为 None（展示层显示 "--"）
    bytes_dl    : 用于「已下载」展示的字节数（取 live_bytes）
    has_started : start is None 时为 False，此时仅百分比有意义
    """

    pct: float
    speed: float
    eta_seconds: float | None
    bytes_dl: int
    total: int
    completed: int
    has_started: bool


class StatAccumulator:
    """线程安全的运行期下载计数器（子线程写 / 主线程读）。"""

    def __init__(self):
        self._lock = threading.Lock()
        self._bytes_total = 0
        self._live_bytes = 0
        self._start = None
        self._total = 0
        self._completed = 0
        self._success = 0
        self._active = False

    def reset(self):
        """回到「未开跑」状态：清零全部计数并置 active=False。

        对应旧代码 ``download_selected`` 里的 ``self.stat = None``——
        此后 ``snapshot().active`` 为 False，展示层据此直接早退。
        """
        with self._lock:
            self._bytes_total = 0
            self._live_bytes = 0
            self._start = None
            self._total = 0
            self._completed = 0
            self._success = 0
            self._active = False

    def start_run(self, total, now=None):
        """开启新一轮下载：记录起始时间与总数，其余计数归零并置 active=True。"""
        with self._lock:
            self._bytes_total = 0
            self._live_bytes = 0
            self._start = time.time() if now is None else now
            self._total = total
            self._completed = 0
            self._success = 0
            self._active = True

    def add_live(self, n):
        """per-chunk 进度回调：只累加实时瞬时字节（仅用于显示，允许轻微误差）。"""
        with self._lock:
            self._live_bytes += n

    def record_success(self, n):
        """单张成功落盘：成功数 +1，准确字节与实时字节同时累加 n。

        缓存复用路径不会触发 add_live，故此处也加 live_bytes，
        以保持「已下载」展示与最终汇总一致（与旧代码逐字节相同）。
        """
        with self._lock:
            self._success += 1
            self._bytes_total += n
            self._live_bytes += n

    def mark_completed(self):
        """单张收尾（无论成败）：完成数 +1 并在同一把锁内返回新值。"""
        with self._lock:
            self._completed += 1
            return self._completed

    def snapshot(self):
        """持锁返回一致的计数拷贝，供 compute_progress 与最终汇总使用。"""
        with self._lock:
            return StatSnapshot(
                bytes_total=self._bytes_total,
                live_bytes=self._live_bytes,
                start=self._start,
                total=self._total,
                completed=self._completed,
                success=self._success,
                active=self._active,
            )


def compute_progress(snap, now=None):
    """纯函数：由计数快照换算百分比 / 速度 / ETA。

    - total == 0 时 pct 取 0.0（对应旧代码 percent_label 写 "0%"）；
    - start is None 时立即返回 has_started=False，调用方只应渲染百分比；
    - ETA 基于「完成文件数 / 耗时」外推剩余文件耗时；无完成项或耗时为 0 时为 None。
    """
    now = time.time() if now is None else now
    pct = snap.completed / snap.total * 100 if snap.total > 0 else 0.0
    if snap.start is None:
        return ProgressView(
            pct=pct,
            speed=0.0,
            eta_seconds=None,
            bytes_dl=snap.live_bytes,
            total=snap.total,
            completed=snap.completed,
            has_started=False,
        )
    elapsed = now - snap.start
    speed = snap.live_bytes / elapsed if elapsed > 0 else 0.0
    if snap.completed > 0 and elapsed > 0:
        rate = snap.completed / elapsed  # 文件/秒
        eta_seconds = (snap.total - snap.completed) / rate
    else:
        eta_seconds = None
    return ProgressView(
        pct=pct,
        speed=speed,
        eta_seconds=eta_seconds,
        bytes_dl=snap.live_bytes,
        total=snap.total,
        completed=snap.completed,
        has_started=True,
    )


def format_size(n):
    """纯函数：把字节数格式化为人类可读单位（与 StatsMixin._fmt_size 逐字节一致）。"""
    n = float(n)
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if n < 1024:
            return f"{n:.1f} {unit}"
        n /= 1024
    return f"{n:.1f} TB"
