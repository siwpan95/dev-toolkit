"""配置单一 schema：CrawlerConfig（dataclass）。

把原先散落在 constants.py 与 config.py 两处的配置默认值、以及 config.py 里两份
近乎相同的手写配置字典（_persist_rc / _build_config_dict），收敛为单一真相来源：

  - 字段默认值只在 constants 与这里声明（不再内联在 config.py）；
  - 类型转换与钳制（workers∈[MIN_WORKERS,MAX_WORKERS_CAP]、preview_cache∈[MIN_PREVIEW_CACHE,MAX_PREVIEW_CACHE_LIMIT]、delay→float 等）
    只在 normalize() 一处完成；
  - UI 读写桥接（from_mixin / to_mixin）也集中在此，config.py 只负责「文件 /
    .crawlerrc」层与需要 THEME_LABELS（依赖 tkinter）的主题应用。

本模块只依赖标准库 + constants，严禁 import tkinter / theme（theme 依赖 tkinter），
以保证配置逻辑可在无显示环境下被纯单测覆盖（见 tests/test_config_schema.py）。
"""

from dataclasses import dataclass
from typing import Optional

from constants import (
    MAX_WORKERS,
    MIN_WORKERS,
    MAX_WORKERS_CAP,
    MIN_PREVIEW_CACHE,
    MAX_PREVIEW_CACHE_LIMIT,
    MAX_PREVIEW_CACHE,
    USE_UA_ROTATION,
    RESPECT_ROBOTS,
    RESUME,
    DELAY_MIN,
    DELAY_MAX,
    PROXY,
)


@dataclass
class CrawlerConfig:
    url: str = ""
    save_dir: str = ""
    workers: int = MAX_WORKERS
    preview_cache: int = MAX_PREVIEW_CACHE
    theme: str = ""
    custom_theme: Optional[dict] = None
    proxy: str = PROXY
    use_ua_rotation: bool = USE_UA_ROTATION
    respect_robots: bool = RESPECT_ROBOTS
    resume: bool = RESUME
    delay_min: float = DELAY_MIN
    delay_max: float = DELAY_MAX
    geometry: str = ""
    paned_ratio: Optional[float] = None

    # -------------------------------------------------- 归一化（单点真相）

    @classmethod
    def normalize(cls, raw) -> "CrawlerConfig":
        """把任意 dict 规整为 CrawlerConfig。

        做类型转换、钳制、缺失键回退默认值、忽略未知键。取代 config.py 里原先
        内联的 `cfg.get(..., DEFAULT)` + 钳制逻辑，成为唯一真相来源。

        行为等价性注意：
          - URL 的 .strip() 在 UI 读取端（from_mixin）完成，此处不清洗，以与原
            _apply_config_dict 对加载配置「不清洗」的行为逐字节一致；
          - 主题回退（未知主题名 → 当前主题）不在此处做，而由
            ConfigMixin._apply_config_theme 完成，因需 THEME_LABELS（依赖 tkinter）。
        """
        raw = raw or {}

        url = str(raw.get("url", ""))
        save_dir = str(raw.get("save_dir", ""))

        # 并发线程数：int 转换 + 钳制 [MIN_WORKERS, MAX_WORKERS_CAP]
        w = raw.get("workers", MAX_WORKERS)
        try:
            w = int(w)
        except (ValueError, TypeError):
            w = MAX_WORKERS
        w = max(MIN_WORKERS, min(MAX_WORKERS_CAP, w))

        # 预览缓存上限：int 转换 + 钳制 [MIN_PREVIEW_CACHE, MAX_PREVIEW_CACHE_LIMIT]
        pc = raw.get("preview_cache", MAX_PREVIEW_CACHE)
        try:
            pc = int(pc)
        except (ValueError, TypeError):
            pc = MAX_PREVIEW_CACHE
        pc = max(MIN_PREVIEW_CACHE, min(MAX_PREVIEW_CACHE_LIMIT, pc))

        theme = raw.get("theme") or ""          # 缺省 / None / "" 均归为 ""
        custom_theme = raw.get("custom_theme", None)
        proxy = str(raw.get("proxy", PROXY))

        use_ua_rotation = bool(raw.get("use_ua_rotation", USE_UA_ROTATION))
        respect_robots = bool(raw.get("respect_robots", RESPECT_ROBOTS))
        resume = bool(raw.get("resume", RESUME))

        delay_min = raw.get("delay_min", DELAY_MIN)
        try:
            delay_min = float(delay_min)
        except (ValueError, TypeError):
            delay_min = DELAY_MIN

        delay_max = raw.get("delay_max", DELAY_MAX)
        try:
            delay_max = float(delay_max)
        except (ValueError, TypeError):
            delay_max = DELAY_MAX

        geometry = str(raw.get("geometry", ""))
        paned_ratio = raw.get("paned_ratio", None)
        if paned_ratio is not None:
            try:
                paned_ratio = float(paned_ratio)
            except (ValueError, TypeError):
                paned_ratio = None

        return cls(
            url=url,
            save_dir=save_dir,
            workers=w,
            preview_cache=pc,
            theme=theme,
            custom_theme=custom_theme,
            proxy=proxy,
            use_ua_rotation=use_ua_rotation,
            respect_robots=respect_robots,
            resume=resume,
            delay_min=delay_min,
            delay_max=delay_max,
            geometry=geometry,
            paned_ratio=paned_ratio,
        )

    # -------------------------------------------------- 持久化 / 导出字典

    def to_rc_dict(self) -> dict:
        """返回持久化 / 导出用的完整字典（含全部字段，geometry / paned_ratio 一并带上）。

        原 _persist_rc 写 14 个键，本方法输出键集合与其逐字节一致。
        """
        return {
            "url": self.url,
            "save_dir": self.save_dir,
            "workers": self.workers,
            "preview_cache": self.preview_cache,
            "theme": self.theme,
            "custom_theme": self.custom_theme,
            "proxy": self.proxy,
            "use_ua_rotation": self.use_ua_rotation,
            "respect_robots": self.respect_robots,
            "resume": self.resume,
            "delay_min": self.delay_min,
            "delay_max": self.delay_max,
            "geometry": self.geometry,
            "paned_ratio": self.paned_ratio,
        }

    # -------------------------------------------------- 与 Mixin 的桥接

    @classmethod
    def from_mixin(cls, mixin) -> "CrawlerConfig":
        """从 Mixin 读取当前 UI 值，构造 CrawlerConfig。

        - URL 在此 .strip()（对应原 _persist_rc / _build_config_dict 的读取路径）；
        - 数值 / v2 增强项经 Mixin 的 _read_* 读取器（其自带 getattr 守卫与默认值）；
        - 窗口几何 / 分栏比例在测试替身或未布局时安全回退，避免 AttributeError。
        """
        url_entry = getattr(mixin, "url_entry", None)
        url = url_entry.get().strip() if url_entry is not None else ""

        save_dir_var = getattr(mixin, "save_dir", None)
        save_dir = save_dir_var.get() if save_dir_var is not None else ""

        read_workers = getattr(mixin, "_read_max_workers", None)
        workers = read_workers() if read_workers is not None else MAX_WORKERS

        read_preview = getattr(mixin, "_read_max_preview_cache", None)
        preview_cache = (
            read_preview() if read_preview is not None else MAX_PREVIEW_CACHE
        )

        theme = getattr(mixin, "current_theme", "")
        custom_theme = getattr(mixin, "_custom_theme", None)

        read_proxy = getattr(mixin, "_read_proxy", None)
        proxy = read_proxy() if read_proxy is not None else PROXY

        read_ua = getattr(mixin, "_read_use_ua_rotation", None)
        use_ua_rotation = read_ua() if read_ua is not None else USE_UA_ROTATION

        read_robots = getattr(mixin, "_read_respect_robots", None)
        respect_robots = read_robots() if read_robots is not None else RESPECT_ROBOTS

        read_resume = getattr(mixin, "_read_resume", None)
        resume = read_resume() if read_resume is not None else RESUME

        read_dmin = getattr(mixin, "_read_delay_min", None)
        delay_min = read_dmin() if read_dmin is not None else DELAY_MIN

        read_dmax = getattr(mixin, "_read_delay_max", None)
        delay_max = read_dmax() if read_dmax is not None else DELAY_MAX

        # 窗口几何：测试替身 / 未布局时回退空串
        root = getattr(mixin, "root", None)
        geometry = ""
        if root is not None and hasattr(root, "geometry"):
            try:
                geometry = root.geometry()
            except Exception:
                geometry = ""

        # 分栏比例：未布局（_get_paned_ratio 返回 None）时回退 paned_ratio_default，
        # 与原 _persist_rc 的 `ratio if ratio is not None else self.paned_ratio_default` 一致
        paned_ratio = getattr(mixin, "paned_ratio_default", None)
        getter = getattr(mixin, "_get_paned_ratio", None)
        if getter is not None:
            try:
                ratio = getter()
            except Exception:
                ratio = None
            if ratio is not None:
                paned_ratio = ratio

        return cls(
            url=url,
            save_dir=save_dir,
            workers=workers,
            preview_cache=preview_cache,
            theme=theme,
            custom_theme=custom_theme,
            proxy=proxy,
            use_ua_rotation=use_ua_rotation,
            respect_robots=respect_robots,
            resume=resume,
            delay_min=delay_min,
            delay_max=delay_max,
            geometry=geometry,
            paned_ratio=paned_ratio,
        )

    def to_mixin(self, mixin) -> None:
        """把值写回 Mixin 的 Tk 控件（对应原 _apply_config_dict 的写入部分）。

        - 非 v2 控件直接写入（与原实现一致，假设其已就绪）；
        - v2 五个控件用 getattr 守卫，确保旧配置 / 测试替身不报错；
        - 主题回退与 combobox 显示标签需 THEME_LABELS（依赖 tkinter），委托
          ConfigMixin._apply_config_theme 完成；
        - 不使用 tk.END（改为等价的字符串 "end"），使本模块无需 import tkinter。
        """
        # URL / 保存目录
        url_entry = getattr(mixin, "url_entry", None)
        if url_entry is not None:
            url_entry.delete(0, "end")
            url_entry.insert(0, self.url)
        save_dir_var = getattr(mixin, "save_dir", None)
        if save_dir_var is not None:
            save_dir_var.set(self.save_dir)
        dir_label = getattr(mixin, "dir_label", None)
        if dir_label is not None:
            dir_label.config(text=self.save_dir)

        # 并发线程数（已钳制）
        workers_var = getattr(mixin, "workers_var", None)
        if workers_var is not None:
            workers_var.set(str(self.workers))

        # 预览缓存上限（已钳制）：同步运行期生效上限
        preview_cache_var = getattr(mixin, "preview_cache_var", None)
        if preview_cache_var is not None:
            preview_cache_var.set(str(self.preview_cache))
        mixin.max_preview_cache = self.preview_cache

        # 自定义配色
        mixin._custom_theme = self.custom_theme

        # 主题（THEME_LABELS 在 config.py → 委托）
        mixin._apply_config_theme(self.theme)

        # v2 增强项：仅当对应控件存在时才写入（兼容测试替身 / 旧配置）
        if getattr(mixin, "proxy_var", None) is not None:
            mixin.proxy_var.set(str(self.proxy))
        if getattr(mixin, "ua_rotation_var", None) is not None:
            mixin.ua_rotation_var.set(bool(self.use_ua_rotation))
        if getattr(mixin, "robots_var", None) is not None:
            mixin.robots_var.set(bool(self.respect_robots))
        if getattr(mixin, "resume_var", None) is not None:
            mixin.resume_var.set(bool(self.resume))
        if getattr(mixin, "delay_min_var", None) is not None:
            mixin.delay_min_var.set(str(self.delay_min))
        if getattr(mixin, "delay_max_var", None) is not None:
            mixin.delay_max_var.set(str(self.delay_max))


# ------------------------------------------------------------------ CrawlPolicy


@dataclass(frozen=True)
class CrawlPolicy:
    """单次爬取/下载操作的运行参数快照（不可变，可安全跨线程传递）。

    与 CrawlerConfig 的分工：CrawlerConfig 是「持久化/UI 桥接」的全量 14 字段
    schema；CrawlPolicy 只承载引擎单次操作所需的 7 个运行参数，在点击时刻
    由 from_config 投影构造，随后按参数传给 CrawlerEngine.analyze/download，
    不在引擎构造期固化——保证「每次点击读取当时 UI 值」的旧行为不变。
    """

    proxy: str = PROXY
    use_ua_rotation: bool = USE_UA_ROTATION
    respect_robots: bool = RESPECT_ROBOTS
    resume: bool = RESUME
    delay_min: float = DELAY_MIN
    delay_max: float = DELAY_MAX
    workers: int = MAX_WORKERS

    @classmethod
    def from_config(cls, cfg):
        """从 CrawlerConfig 直投影 7 个运行字段（不做二次转换/钳制）。"""
        return cls(
            proxy=cfg.proxy,
            use_ua_rotation=cfg.use_ua_rotation,
            respect_robots=cfg.respect_robots,
            resume=cfg.resume,
            delay_min=cfg.delay_min,
            delay_max=cfg.delay_max,
            workers=cfg.workers,
        )

    def proxy_list(self):
        """代理池列表：逗号切分、过滤空白项。

        逐字节复刻原 crawl.py 的
        ``[p for p in proxy_raw.split(",") if p.strip()]``——
        只过滤、不 strip 元素本身（保留原有的前后空白语义）。
        """
        return [p for p in self.proxy.split(",") if p.strip()]

    def delay_range(self):
        """返回 (min, max) 礼貌延时区间：钳负数到 0.0，并保证 min <= max。

        逐字节复刻原 StatsMixin._read_delay_min/_read_delay_max/_read_delay_range
        的取值语义（max(0.0, float(...)) + 交换保证有序）。
        """
        lo = max(0.0, float(self.delay_min))
        hi = max(0.0, float(self.delay_max))
        if lo > hi:
            lo, hi = hi, lo
        return lo, hi
