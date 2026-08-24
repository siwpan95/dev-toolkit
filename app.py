"""ImageCrawlerApp：GUI 协调器，组合各 Mixin 向外暴露统一类。"""

import os
import queue
import threading
import time
from collections import OrderedDict

import tkinter as tk
from tkinter import ttk, scrolledtext

from theme import ThemeMixin, THEME_LABELS, THEMES, _detect_system_dark
from config import ConfigMixin, CONFIG_PATH
from linkpanel import LinkPanelMixin
from stats import StatsMixin
from crawl import CrawlMixin
from constants import (
    MAX_WORKERS,
    MIN_PREVIEW_CACHE,
    MAX_PREVIEW_CACHE,
    MAX_PREVIEW_CACHE_LIMIT,
    UI_POLL_MS,
    USE_UA_ROTATION,
    RESPECT_ROBOTS,
    RESUME,
    DELAY_MIN,
    DELAY_MAX,
    PROXY,
)
from crawl_events import GuiCrawlEvents
from stats_core import StatAccumulator
from crawler_core import fetch_image_bytes
from crawler_engine import CrawlerEngine


class BaseApp:
    """共享状态契约（显式声明）。

    ImageCrawlerApp 通过继承本类获得全部「由协调器统一初始化、各 Mixin 通过
    self.* 访问」的共享状态。Mixin 不再依赖隐式约定去读/写这些属性——本类集中
    声明其类型、默认值与读写归属，使契约从「靠约定」变为「靠声明」。

    契约清单（属性名 : 类型 — 默认值 — 读写归属）：
      root                   : tk.Tk                     — (构造注入)   — 协调器写 / 全局读
      ui_queue              : queue.Queue               — queue.Queue() — 子线程 write(put) / 主线程 read(get)
      accumulator           : StatAccumulator           — StatAccumulator() — Crawl 写 / Stats 读（自带内部锁）
      engine                : CrawlerEngine             — CrawlerEngine(...) — Crawl 委托 / 协调器构造
                                （stop_event / preview_executor 已迁入引擎自管）
      crawl_events          : CrawlEvents               — GuiCrawlEvents(ui_queue) — 逻辑层写 / 主线程 _poll_ui 消费
      preview_cache         : collections.OrderedDict   — OrderedDict() — Stats 写 / LinkPanel+Crawl 读
      preview_cache_lock    : threading.Lock            — threading.Lock() — Stats/Crawl 写保护
      max_preview_cache     : int                       — MAX_PREVIEW_CACHE — 协调器/Config 写
      current_theme         : str                       — rc['theme']|'system' — Theme 读写
      _custom_theme         : dict | None               — rc['custom_theme'] — Theme/Config 读写
      _url_default          : str                       — rc['url']|'' — 协调器读
      _workers_default      : int                       — rc['workers']|MAX_WORKERS — 协调器读
      _preview_cache_default: int                       — rc['preview_cache']|MAX_PREVIEW_CACHE — 协调器读
      _proxy_default        : str                       — rc['proxy']|PROXY — 协调器读
      _ua_rotation_default  : bool                      — rc['use_ua_rotation']|USE_UA_ROTATION — 协调器读
      _robots_default       : bool                      — rc['respect_robots']|RESPECT_ROBOTS — 协调器读
      _resume_default       : bool                      — rc['resume']|RESUME — 协调器读
      _delay_min_default    : float                     — rc['delay_min']|DELAY_MIN — 协调器读
      _delay_max_default    : float                     — rc['delay_max']|DELAY_MAX — 协调器读
      geometry_default      : str                       — rc['geometry']|'1000x680' — 协调器写 root.geometry
      paned_ratio_default   : float                     — rc['paned_ratio']|0.4 — 协调器读
      save_dir              : tk.StringVar              — rc['save_dir']|cwd/downloaded_images — 协调器/Config 读写
      _config_timer         : None                      — None        — 协调器读写（尺寸防抖）
      found_urls            : list                      — []          — LinkPanel 写 / Crawl 读
      link_checkbuttons     : list                      — []          — LinkPanel 读写
      link_vars             : list                      — []          — LinkPanel 读写
      link_thumbs           : dict                      — {}          — LinkPanel 读写
      run_mode              : str                       — 'idle'      — Crawl 写 / 协调器读
      _thumb_refs           : list                      — []          — LinkPanel 读写
      _thumb_count          : int                       — 0           — LinkPanel 读写
      _thumb_placeholder    : ttk.Label | None          — None        — LinkPanel/Theme 读写
      # —— 以下为 ImageCrawlerApp._build_widgets 创建、各 Mixin 只读的 UI 控件引用 ——
      url_entry dir_label workers_var workers_spin preview_cache_var preview_cache_spin
      theme_var theme_combo proxy_var proxy_entry ua_rotation_var robots_var resume_var
      delay_min_var delay_max_var delay_min_entry delay_max_entry
      analyze_btn download_btn stop_btn progress percent_label stats_label
      paned log_text notebook link_tab link_count_label link_canvas link_scroll link_inner
      thumb_tab thumb_canvas thumb_scroll thumb_inner

    说明：下方仅以「类型注解」做显式声明（不在此处赋值），真实默认值由 __init__ 设定，
    以免把可变对象（Lock / Queue / OrderedDict）误置为类级共享实例、引发跨实例串扰。
    """

    # —— 显式类型声明（注解，不在类级赋值）——
    root: "tk.Tk"
    ui_queue: "queue.Queue"
    accumulator: "StatAccumulator"
    engine: "CrawlerEngine"
    crawl_events: "GuiCrawlEvents"
    preview_cache: "collections.OrderedDict"
    preview_cache_lock: "threading.Lock"
    max_preview_cache: int
    current_theme: str
    _custom_theme: "dict | None"
    _url_default: str
    _workers_default: int
    _preview_cache_default: int
    _proxy_default: str
    _ua_rotation_default: bool
    _robots_default: bool
    _resume_default: bool
    _delay_min_default: float
    _delay_max_default: float
    geometry_default: str
    paned_ratio_default: float
    save_dir: "tk.StringVar"
    _config_timer: "None"
    found_urls: list
    link_checkbuttons: list
    link_vars: list
    link_thumbs: dict
    run_mode: str
    _thumb_refs: list
    _thumb_count: int
    _thumb_placeholder: "ttk.Label | None"
    # UI 控件引用（仅声明；实例值由 ImageCrawlerApp._build_widgets 创建）
    url_entry: "ttk.Entry"
    dir_label: "ttk.Label"
    workers_var: "tk.StringVar"
    workers_spin: "ttk.Spinbox"
    preview_cache_var: "tk.IntVar"
    preview_cache_spin: "ttk.Spinbox"
    theme_var: "tk.StringVar"
    theme_combo: "ttk.Combobox"
    proxy_var: "tk.StringVar"
    proxy_entry: "ttk.Entry"
    ua_rotation_var: "tk.BooleanVar"
    robots_var: "tk.BooleanVar"
    resume_var: "tk.BooleanVar"
    delay_min_var: "tk.StringVar"
    delay_max_var: "tk.StringVar"
    delay_min_entry: "ttk.Entry"
    delay_max_entry: "ttk.Entry"
    analyze_btn: "ttk.Button"
    download_btn: "ttk.Button"
    stop_btn: "ttk.Button"
    progress: "ttk.Progressbar"
    percent_label: "ttk.Label"
    stats_label: "ttk.Label"
    paned: "ttk.PanedWindow"
    log_text: "scrolledtext.ScrolledText"
    notebook: "ttk.Notebook"
    link_tab: "ttk.Frame"
    link_count_label: "ttk.Label"
    link_canvas: "tk.Canvas"
    link_scroll: "ttk.Scrollbar"
    link_inner: "tk.Frame"
    thumb_tab: "ttk.Frame"
    thumb_canvas: "tk.Canvas"
    thumb_scroll: "ttk.Scrollbar"
    thumb_inner: "tk.Frame"

    def __init__(self, root):
        """集中初始化全部共享状态（原 ImageCrawlerApp.__init__ 的共享状态部分）。

        关键契约与顺序（历史修复项仍须保持有效）：
          - geometry_default 必须先于 self.root.geometry(...) 赋值，否则启动即 AttributeError；
          - preview_cache_lock = threading.Lock() 必须初始化，否则 _cache_preview /
            _download_worker 跨线程访问 preview_cache 会 NameError / AttributeError。

        必须在主线程调用。5 个 Mixin 均无 __init__，MRO 上本方法只执行一次。
        """
        self.root = root
        # 尽早读取配置：几何尺寸与各默认值均依赖它
        # （修复 geometry_default 先于赋值被读取、导致启动即 AttributeError 的问题）
        rc = self._read_rc()
        self.geometry_default = rc.get("geometry", "1000x680")
        self.root.title("简易图片爬虫")
        self.root.geometry(self.geometry_default)
        self.root.minsize(760, 540)
        self.root.resizable(True, True)

        # 从 .crawlerrc 统一加载配置（主题 / URL / 保存目录 / 线程数 + v2 增强项）
        self.current_theme = rc.get("theme", "system")
        self._custom_theme = rc.get("custom_theme")  # 自定义配色（完整调色板或 None）
        self._url_default = rc.get("url", "")
        self._workers_default = rc.get("workers", MAX_WORKERS)
        self._preview_cache_default = rc.get("preview_cache", MAX_PREVIEW_CACHE)
        # v2 增强项默认值（旧 .crawlerrc 缺失时回退常量）
        self._proxy_default = rc.get("proxy", PROXY)
        self._ua_rotation_default = rc.get("use_ua_rotation", USE_UA_ROTATION)
        self._robots_default = rc.get("respect_robots", RESPECT_ROBOTS)
        self._resume_default = rc.get("resume", RESUME)
        self._delay_min_default = rc.get("delay_min", DELAY_MIN)
        self._delay_max_default = rc.get("delay_max", DELAY_MAX)
        self.paned_ratio_default = rc.get("paned_ratio", 0.4)
        self.save_dir = tk.StringVar(
            value=rc.get("save_dir", os.path.join(os.getcwd(), "downloaded_images"))
        )

        # 子线程 -> 主线程 的 UI 消息队列：
        #   ("log"|"progress"|"progress_max"|"state"|"thumb"|"links"|"preview", payload)
        self.ui_queue = queue.Queue()
        # 逻辑层唯一的事件出口：只做 ui_queue.put，形状与 _ui_* 一致
        self.crawl_events = GuiCrawlEvents(self.ui_queue)
        # 尺寸变化防抖定时器（避免频繁写 .crawlerrc）
        self._config_timer = None

        # 链接勾选预览状态
        self.found_urls = []
        self.link_checkbuttons = []  # [(url, BooleanVar, widget), ...]
        self.link_vars = []  # [BooleanVar, ...]
        self.link_thumbs = {}  # url -> 链接行缩略图 Label（用于贴预览图）

        # 预览抓取状态
        self.preview_cache = OrderedDict()  # url -> 原始字节（LRU 上限保护内存）
        self.preview_cache_lock = threading.Lock()  # 保护 preview_cache 的跨线程读写
        self.max_preview_cache = MAX_PREVIEW_CACHE  # 运行期生效的缓存上限（analyze 时从界面读取）
        self.run_mode = "idle"  # 按钮状态机当前所处阶段

        # 缩略图引用（防止被 GC 回收导致不显示）
        self._thumb_refs = []
        self._thumb_count = 0
        self._thumb_placeholder = None

        # 运行期统计由 StatAccumulator 持有（内部自带锁，子线程写 / 主线程读）：
        #   bytes: 准确已下载字节（仅成功落盘才累加，用于最终汇总）
        #   live_bytes: 实时瞬时字节（逐块回调累加，允许重试造成的轻微误差，仅供显示）
        #   start: 开始时间戳；total: 图片总数；completed: 已完成数；success: 成功数
        self.accumulator = StatAccumulator()

        # 爬取/下载引擎（tkinter-free）：注入共享的事件出口 / 统计 / 预览缓存引用；
        # stop_event 与 preview_executor 由引擎自管（原本类共享状态迁入）。
        # 依赖顺序：crawl_events / preview_cache / preview_cache_lock 必须已就绪。
        self.engine = CrawlerEngine(
            events=self.crawl_events,
            accumulator=self.accumulator,
            preview_cache=self.preview_cache,
            preview_cache_lock=self.preview_cache_lock,
        )


class ImageCrawlerApp(BaseApp, ThemeMixin, ConfigMixin, LinkPanelMixin, StatsMixin, CrawlMixin):

    def __init__(self, root):
        """GUI 协调器初始化：委托 BaseApp 集中初始化共享状态，再构建窗口与 UI 接线。

        Mixin 无 __init__，super().__init__(root) 在 MRO 上仅触发 BaseApp.__init__ 一次。
        """
        super().__init__(root)  # 集中初始化全部共享状态（root/ui_queue/…/stat）
        self._build_widgets()
        self._apply_theme(self.current_theme)
        self._set_buttons("idle")
        self.root.protocol("WM_DELETE_WINDOW", self._on_close)
        # 窗口尺寸 / 分栏比例：从 .crawlerrc 恢复（布局就绪后再设置分栏）
        self.root.after(60, lambda: self._apply_paned_ratio(self.paned_ratio_default))
        self.root.bind("<Configure>", self._on_configure)
        # 启动 UI 队列轮询（必须在主线程）
        self.root.after(UI_POLL_MS, self._poll_ui)

    # ------------------------------------------------------------------ UI

    def _build_widgets(self):
        """构建全部 Tk 控件与布局（标题栏 / 链接面板 / 统计栏 / 日志 / 按钮）。

        仅在 __init__ 中调用一次；所有控件引用挂到 self.* 供各 Mixin 与
        UI 事件处理方法使用。必须在主线程执行。
        """
        # 顶部标题栏
        header = ttk.Frame(self.root)
        header.pack(fill=tk.X, padx=10, pady=(10, 4))
        ttk.Label(header, text="简易图片爬虫", font=("Segoe UI", 16, "bold")).pack(
            side=tk.LEFT
        )
        ttk.Label(
            header, text="Thread-safe · 并发下载 · 链接勾选 · 主题切换", foreground="gray"
        ).pack(side=tk.LEFT, padx=10)

        # 控制区（固定高度）
        ctrl_container = ttk.Frame(self.root)
        ctrl_container.pack(fill=tk.X, padx=10, pady=(0, 4))

        # 目标网页
        url_frame = ttk.LabelFrame(ctrl_container, text="目标网页", padding=10)
        url_frame.pack(fill=tk.X, pady=3)
        ttk.Label(url_frame, text="URL:").grid(row=0, column=0, sticky=tk.W)
        self.url_entry = ttk.Entry(url_frame, width=60)
        self.url_entry.grid(row=0, column=1, padx=5, sticky=tk.EW)
        if self._url_default:
            self.url_entry.insert(0, self._url_default)
        url_frame.columnconfigure(1, weight=1)

        # 保存位置
        dir_frame = ttk.LabelFrame(ctrl_container, text="保存位置", padding=10)
        dir_frame.pack(fill=tk.X, pady=3)
        self.dir_label = ttk.Label(
            dir_frame, text=self.save_dir.get(), relief=tk.SUNKEN, anchor=tk.W
        )
        self.dir_label.grid(row=0, column=0, sticky=tk.EW, padx=(0, 5))
        dir_frame.columnconfigure(0, weight=1)
        ttk.Button(dir_frame, text="浏览...", command=self.browse_directory).grid(
            row=0, column=1
        )

        # 选项：并发线程数 + 主题
        opt_frame = ttk.LabelFrame(ctrl_container, text="选项", padding=10)
        opt_frame.pack(fill=tk.X, pady=3)
        ttk.Label(opt_frame, text="并发线程数:").grid(row=0, column=0, sticky=tk.W)
        self.workers_var = tk.StringVar(value=str(self._workers_default))
        self.workers_spin = ttk.Spinbox(
            opt_frame,
            from_=1,
            to=32,
            increment=1,
            width=6,
            textvariable=self.workers_var,
        )
        self.workers_spin.grid(row=0, column=1, padx=5, sticky=tk.W)
        ttk.Label(opt_frame, text="预览缓存上限:").grid(
            row=1, column=0, sticky=tk.W, pady=(6, 0)
        )
        self.preview_cache_var = tk.IntVar(value=self._preview_cache_default)
        self.preview_cache_spin = ttk.Spinbox(
            opt_frame,
            from_=MIN_PREVIEW_CACHE,
            to=MAX_PREVIEW_CACHE_LIMIT,
            increment=10,
            width=6,
            textvariable=self.preview_cache_var,
        )
        self.preview_cache_spin.grid(row=1, column=1, padx=5, sticky=tk.W, pady=(6, 0))
        ttk.Button(
            opt_frame,
            text="恢复默认",
            width=8,
            command=lambda: self.preview_cache_var.set(MAX_PREVIEW_CACHE),
        ).grid(row=1, column=2, padx=(5, 0), sticky=tk.W, pady=(6, 0))

        ttk.Label(opt_frame, text="主题:").grid(row=0, column=2, padx=(20, 5), sticky=tk.W)
        self.theme_var = tk.StringVar(value=THEME_LABELS.get(self.current_theme, "跟随系统"))
        self.theme_combo = ttk.Combobox(
            opt_frame,
            width=10,
            state="readonly",
            textvariable=self.theme_var,
            values=list(THEME_LABELS.values()),
        )
        self.theme_combo.grid(row=0, column=3, sticky=tk.W)
        self.theme_combo.bind("<<ComboboxSelected>>", self._on_theme_change)

        # 增强选项：反爬 / 代理 / 礼貌抓取（v2）
        adv_frame = ttk.LabelFrame(
            ctrl_container, text="增强选项（反爬 / 代理 / 礼貌）", padding=10
        )
        adv_frame.pack(fill=tk.X, pady=3)
        ttk.Label(adv_frame, text="代理:").grid(row=0, column=0, sticky=tk.W)
        self.proxy_var = tk.StringVar(value=self._proxy_default)
        self.proxy_entry = ttk.Entry(
            adv_frame, width=46, textvariable=self.proxy_var
        )
        self.proxy_entry.grid(row=0, column=1, columnspan=3, padx=5, sticky=tk.EW)
        self.proxy_entry.bind("<FocusOut>", lambda e: self._persist_rc())
        ttk.Label(
            adv_frame, text="单代理或逗号分隔的代理池；留空不使用", foreground="gray"
        ).grid(row=0, column=4, padx=(5, 0), sticky=tk.W)

        self.ua_rotation_var = tk.BooleanVar(value=self._ua_rotation_default)
        self.robots_var = tk.BooleanVar(value=self._robots_default)
        self.resume_var = tk.BooleanVar(value=self._resume_default)
        ttk.Checkbutton(
            adv_frame, text="UA 轮换", variable=self.ua_rotation_var,
            command=lambda: self._persist_rc(),
        ).grid(row=1, column=0, sticky=tk.W, pady=(6, 0))
        ttk.Checkbutton(
            adv_frame, text="遵守 robots.txt", variable=self.robots_var,
            command=lambda: self._persist_rc(),
        ).grid(row=1, column=1, sticky=tk.W, pady=(6, 0))
        ttk.Checkbutton(
            adv_frame, text="断点续传", variable=self.resume_var,
            command=lambda: self._persist_rc(),
        ).grid(row=1, column=2, sticky=tk.W, pady=(6, 0))

        ttk.Label(adv_frame, text="礼貌延时:").grid(
            row=2, column=0, sticky=tk.W, pady=(6, 0)
        )
        self.delay_min_var = tk.StringVar(value=str(self._delay_min_default))
        self.delay_max_var = tk.StringVar(value=str(self._delay_max_default))
        self.delay_min_entry = ttk.Entry(
            adv_frame, width=6, textvariable=self.delay_min_var
        )
        self.delay_min_entry.grid(row=2, column=1, padx=5, pady=(6, 0), sticky=tk.W)
        ttk.Label(adv_frame, text="~").grid(row=2, column=2, pady=(6, 0))
        self.delay_max_entry = ttk.Entry(
            adv_frame, width=6, textvariable=self.delay_max_var
        )
        self.delay_max_entry.grid(row=2, column=3, padx=5, pady=(6, 0), sticky=tk.W)
        ttk.Label(adv_frame, text="秒/张（随机）", foreground="gray").grid(
            row=2, column=4, padx=(5, 0), pady=(6, 0), sticky=tk.W
        )
        self.delay_min_entry.bind("<FocusOut>", lambda e: self._persist_rc())
        self.delay_max_entry.bind("<FocusOut>", lambda e: self._persist_rc())

        # 配置存取 + 操作按钮
        action_frame = ttk.Frame(ctrl_container)
        action_frame.pack(fill=tk.X, pady=3)
        self.analyze_btn = ttk.Button(
            action_frame, text="分析网页", command=self.analyze_page, style="Accent.TButton"
        )
        self.analyze_btn.pack(side=tk.LEFT, padx=5)
        self.download_btn = ttk.Button(
            action_frame, text="下载选中", command=self.download_selected,
            style="Accent.TButton", state=tk.DISABLED,
        )
        self.download_btn.pack(side=tk.LEFT, padx=5)
        self.stop_btn = ttk.Button(
            action_frame, text="停止", command=self.stop_crawl, style="Danger.TButton",
            state=tk.DISABLED,
        )
        self.stop_btn.pack(side=tk.LEFT, padx=5)
        ttk.Button(action_frame, text="保存配置", command=self.save_config).pack(
            side=tk.LEFT, padx=(15, 5)
        )
        ttk.Button(action_frame, text="加载配置", command=self.load_config).pack(
            side=tk.LEFT, padx=5
        )

        # 进度条 + 百分比
        prog_frame = ttk.Frame(self.root)
        prog_frame.pack(fill=tk.X, padx=10, pady=3)
        self.progress = ttk.Progressbar(prog_frame, mode="determinate")
        self.progress.pack(side=tk.LEFT, fill=tk.X, expand=True, padx=(0, 5))
        self.percent_label = ttk.Label(prog_frame, text="0%", width=6, anchor=tk.E)
        self.percent_label.pack(side=tk.RIGHT)

        # 速度 / ETA / 已下载量
        self.stats_label = ttk.Label(self.root, text="速度 -- · ETA -- · 已下载 0 B")
        self.stats_label.pack(fill=tk.X, padx=10, pady=(0, 3))

        # 主水平分栏：左=日志，右=链接预览 / 缩略图（Notebook）
        self.paned = ttk.PanedWindow(self.root, orient=tk.HORIZONTAL)
        self.paned.pack(fill=tk.BOTH, expand=True, padx=10, pady=(0, 10))
        left = ttk.Frame(self.paned)
        right = ttk.Frame(self.paned)
        self.paned.add(left, weight=2)
        self.paned.add(right, weight=3)

        # 左侧：日志
        log_frame = ttk.LabelFrame(left, text="日志", padding=5)
        log_frame.pack(fill=tk.BOTH, expand=True, padx=10, pady=10)
        self.log_text = scrolledtext.ScrolledText(
            log_frame, state="disabled", wrap=tk.WORD
        )
        self.log_text.pack(fill=tk.BOTH, expand=True)

        # 右侧：Notebook（图片链接 / 下载预览）
        self.notebook = ttk.Notebook(right)
        self.notebook.pack(fill=tk.BOTH, expand=True, padx=10, pady=10)

        # ---- 图片链接页 ----
        self.link_tab = ttk.Frame(self.notebook)
        self.notebook.add(self.link_tab, text="图片链接")
        link_bar = ttk.Frame(self.link_tab)
        link_bar.pack(fill=tk.X, padx=6, pady=4)
        self.link_count_label = ttk.Label(link_bar, text="尚未分析")
        self.link_count_label.pack(side=tk.LEFT)
        ttk.Button(link_bar, text="全选", command=lambda: self._toggle_all(True)).pack(
            side=tk.LEFT, padx=3
        )
        ttk.Button(link_bar, text="全不选", command=lambda: self._toggle_all(False)).pack(
            side=tk.LEFT, padx=3
        )
        ttk.Button(link_bar, text="反选", command=self._toggle_invert).pack(
            side=tk.LEFT, padx=3
        )
        self.link_canvas = tk.Canvas(self.link_tab, highlightthickness=0)
        self.link_scroll = ttk.Scrollbar(
            self.link_tab, orient=tk.VERTICAL, command=self.link_canvas.yview
        )
        self.link_canvas.configure(yscrollcommand=self.link_scroll.set)
        self.link_canvas.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        self.link_scroll.pack(side=tk.RIGHT, fill=tk.Y)
        self.link_inner = tk.Frame(self.link_canvas)
        self.link_canvas.create_window((0, 0), window=self.link_inner, anchor=tk.NW)
        self.link_inner.bind(
            "<Configure>",
            lambda e: self.link_canvas.configure(
                scrollregion=self.link_canvas.bbox("all")
            ),
        )
        self.link_canvas.bind(
            "<Enter>",
            lambda e: self.link_canvas.bind_all("<MouseWheel>", self._on_link_scroll),
        )
        self.link_canvas.bind(
            "<Leave>", lambda e: self.link_canvas.unbind_all("<MouseWheel>")
        )

        # ---- 下载预览页 ----
        self.thumb_tab = ttk.Frame(self.notebook)
        self.notebook.add(self.thumb_tab, text="下载预览")
        self.thumb_canvas = tk.Canvas(self.thumb_tab, highlightthickness=0)
        self.thumb_scroll = ttk.Scrollbar(
            self.thumb_tab, orient=tk.VERTICAL, command=self.thumb_canvas.yview
        )
        self.thumb_canvas.configure(yscrollcommand=self.thumb_scroll.set)
        self.thumb_canvas.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        self.thumb_scroll.pack(side=tk.RIGHT, fill=tk.Y)
        self.thumb_inner = tk.Frame(self.thumb_canvas)
        self.thumb_canvas.create_window((0, 0), window=self.thumb_inner, anchor=tk.NW)
        self.thumb_inner.bind(
            "<Configure>",
            lambda e: self.thumb_canvas.configure(
                scrollregion=self.thumb_canvas.bbox("all")
            ),
        )
        self.thumb_canvas.bind(
            "<Enter>",
            lambda e: self.thumb_canvas.bind_all("<MouseWheel>", self._on_thumb_scroll),
        )
        self.thumb_canvas.bind(
            "<Leave>", lambda e: self.thumb_canvas.unbind_all("<MouseWheel>")
        )
        self._thumb_placeholder = ttk.Label(
            self.thumb_inner, text="下载完成后这里显示缩略图", foreground="gray"
        )
        self._thumb_placeholder.pack(padx=10, pady=20)

    # ----------------------------------------------------- 配置统一存取

    def _on_configure(self, event):
        """根窗口尺寸变化后（防抖）持久化几何信息与分栏比例到 .crawlerrc。"""
        if event.widget is not self.root:
            return
        if self._config_timer is not None:
            self.root.after_cancel(self._config_timer)
        self._config_timer = self.root.after(600, self._persist_rc)


    def _get_paned_ratio(self):
        """返回左侧面板占整体宽度的比例（0~1，已钳制到 0.15~0.85）；窗口未布局返回 None。"""
        try:
            total = self.paned.winfo_width()
            if total <= 1:
                return None
            pos = self.paned.sashpos(0)
            if pos is None or pos < 0:
                return None
            return max(0.15, min(0.85, pos / total))
        except Exception:
            return None


    def _apply_paned_ratio(self, ratio):
        """按左侧占比设置分栏位置；窗口尚未布局时延迟重试。"""
        if ratio is None:
            return
        try:
            total = self.paned.winfo_width()
            if total <= 1:
                self.root.after(60, lambda: self._apply_paned_ratio(ratio))
                return
            pos = int(max(0.15, min(0.85, ratio)) * total)
            self.paned.sashpos(0, pos)
        except Exception:
            pass

    # ----------------------------------------------------- 主题相关

    def _poll_ui(self):
        """从队列取消息并更新 UI（仅在主线程执行，线程安全）。"""
        try:
            while True:
                kind, payload = self.ui_queue.get_nowait()
                if kind == "log":
                    self._write_log(payload)
                elif kind == "progress":
                    self.progress["value"] = payload
                elif kind == "progress_max":
                    self.progress["maximum"] = payload
                elif kind == "state":
                    self._set_buttons(payload)
                elif kind == "thumb":
                    self._add_thumbnail(payload)
                elif kind == "links":
                    self._build_link_list(payload)
                elif kind == "preview":
                    self._on_preview(*payload)
                elif kind == "preview_progress":
                    self._on_preview_progress(*payload)
        except queue.Empty:
            pass
        finally:
            self._update_stats_display()
            self.root.after(UI_POLL_MS, self._poll_ui)


    def _write_log(self, message):
        self.log_text.configure(state="normal")
        self.log_text.insert(tk.END, message + "\n")
        self.log_text.see(tk.END)
        self.log_text.configure(state="disabled")

    # 子线程调用的“投递”接口（不直接碰 Tk）

    def _ui_log(self, msg):
        self.ui_queue.put(("log", msg))


    def _ui_progress(self, value):
        self.ui_queue.put(("progress", value))


    def _ui_progress_max(self, value):
        self.ui_queue.put(("progress_max", value))


    def _ui_state(self, mode):
        self.ui_queue.put(("state", mode))


    def _ui_thumb(self, filepath):
        self.ui_queue.put(("thumb", filepath))


    def _ui_links(self, urls):
        self.ui_queue.put(("links", urls))


    def _ui_preview(self, url, raw):
        self.ui_queue.put(("preview", (url, raw)))

    # -------------------------------------------------- 按钮状态机

    def _set_buttons(self, mode):
        self.run_mode = mode
        states = {
            "idle": (tk.NORMAL, tk.DISABLED, tk.DISABLED),
            "analyzing": (tk.DISABLED, tk.DISABLED, tk.DISABLED),
            "previewing": (tk.NORMAL, tk.NORMAL, tk.NORMAL),  # 预览抓取中：可停止取消
            "ready": (tk.NORMAL, tk.NORMAL, tk.DISABLED),
            "downloading": (tk.DISABLED, tk.DISABLED, tk.NORMAL),
        }
        a, d, s = states.get(mode, states["idle"])
        self.analyze_btn.config(state=a)
        self.download_btn.config(state=d)
        self.stop_btn.config(state=s)

    # -------------------------------------------------- 链接勾选预览
