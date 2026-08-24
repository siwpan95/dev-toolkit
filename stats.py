"""下载/预览统计、格式化与预览缓存上限控制。"""

from collections import OrderedDict

from constants import (
    MAX_WORKERS,
    MIN_WORKERS,
    MAX_WORKERS_CAP,
    MAX_PREVIEW_CACHE,
    MIN_PREVIEW_CACHE,
    MAX_PREVIEW_CACHE_LIMIT,
    USE_UA_ROTATION,
    RESPECT_ROBOTS,
    RESUME,
    DELAY_MIN,
    DELAY_MAX,
    PROXY,
)
from stats_core import compute_progress, format_size
class StatsMixin:

    def _cache_preview(self, url, raw):
        """把预览原始字节写入缓存；超出上限按 LRU 淘汰最旧项以控制内存。

        该缓存仅为「下载选中」时复用已抓取字节、避免重复下载而存在；
        若某 url 在下载阶段已被淘汰，worker 会回退为重新下载，正确性不受影响。
        读写受 preview_cache_lock 保护（主线程写入、子线程清理/读取跨线程共享）。
        """
        with self.preview_cache_lock:
            cache = self.preview_cache
            cache.pop(url, None)  # 若已存在先移除，保证插入后处于“最新”位置
            cache[url] = raw
            cap = getattr(self, "max_preview_cache", MAX_PREVIEW_CACHE)
            while len(cache) > cap:
                cache.popitem(last=False)  # 淘汰最旧


    def _read_max_workers(self):
        """从界面读取并钳制并发线程数（MIN_WORKERS~MAX_WORKERS_CAP）。"""
        try:
            n = int(self.workers_var.get())
        except ValueError:
            n = MAX_WORKERS
        return max(MIN_WORKERS, min(MAX_WORKERS_CAP, n))


    def _read_max_preview_cache(self):
        """从界面读取并钳制预览缓存上限（MIN_PREVIEW_CACHE~MAX_PREVIEW_CACHE_LIMIT）。

        供界面可配置项与 .crawlerrc 持久化共用；控件未初始化时回退默认上限。
        """
        var = getattr(self, "preview_cache_var", None)
        if var is None:
            return MAX_PREVIEW_CACHE
        try:
            n = int(var.get())
        except (ValueError, TypeError):
            n = MAX_PREVIEW_CACHE
        return max(MIN_PREVIEW_CACHE, min(MAX_PREVIEW_CACHE_LIMIT, n))


    # -------------------------------------------------- v2 增强项读取（带缺省）

    def _read_proxy(self):
        """读取代理配置字符串（单代理或逗号分隔的代理池）；控件缺失时回退默认。"""
        var = getattr(self, "proxy_var", None)
        if var is None:
            return PROXY
        try:
            return str(var.get()).strip()
        except (ValueError, TypeError):
            return PROXY

    def _read_use_ua_rotation(self):
        var = getattr(self, "ua_rotation_var", None)
        if var is None:
            return USE_UA_ROTATION
        try:
            return bool(var.get())
        except (ValueError, TypeError):
            return USE_UA_ROTATION

    def _read_respect_robots(self):
        var = getattr(self, "robots_var", None)
        if var is None:
            return RESPECT_ROBOTS
        try:
            return bool(var.get())
        except (ValueError, TypeError):
            return RESPECT_ROBOTS

    def _read_resume(self):
        var = getattr(self, "resume_var", None)
        if var is None:
            return RESUME
        try:
            return bool(var.get())
        except (ValueError, TypeError):
            return RESUME

    def _read_delay_min(self):
        var = getattr(self, "delay_min_var", None)
        if var is None:
            return DELAY_MIN
        try:
            return max(0.0, float(var.get()))
        except (ValueError, TypeError):
            return DELAY_MIN

    def _read_delay_max(self):
        var = getattr(self, "delay_max_var", None)
        if var is None:
            return DELAY_MAX
        try:
            return max(0.0, float(var.get()))
        except (ValueError, TypeError):
            return DELAY_MAX

    def _read_delay_range(self):
        """返回 (min, max) 礼貌延时区间，并保证 min <= max。"""
        lo = self._read_delay_min()
        hi = self._read_delay_max()
        if lo > hi:
            lo, hi = hi, lo
        return lo, hi


    def _update_stats_display(self):
        """主线程：根据运行期统计刷新百分比 / 速度 / ETA / 已下载量。

        换算全部交给 stats_core.compute_progress（纯函数），本方法只负责写控件。
        早退顺序不可调换：未开跑（has_started=False）时百分比已写、stats_label 保持
        上一次内容，与改造前「start is None 时先写 percent 再 return」逐字节一致。
        """
        snap = self.accumulator.snapshot()
        if not snap.active:
            return
        view = compute_progress(snap)
        self.percent_label.config(text=f"{view.pct:.0f}%")
        if not view.has_started:
            return
        eta = "--" if view.eta_seconds is None else self._fmt_time(view.eta_seconds)
        self.stats_label.config(
            text=(
                f"速度 {self._fmt_size(view.speed)}/s · "
                f"ETA {eta} · 已下载 {self._fmt_size(view.bytes_dl)}"
            )
        )


    @staticmethod
    def _fmt_size(n):
        """格式化字节数为人类可读单位（委托 stats_core.format_size，行为不变）。"""
        return format_size(n)


    @staticmethod
    def _fmt_time(sec):
        sec = int(sec)
        if sec < 0:
            sec = 0
        m, s = divmod(sec, 60)
        h, m = divmod(m, 60)
        return f"{h}:{m:02d}:{s:02d}" if h > 0 else f"{m:02d}:{s:02d}"

    # ----------------------------------------------------------- 交互
