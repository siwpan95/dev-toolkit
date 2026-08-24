"""共享常量：缩略图尺寸、并发数、预览缓存上限等。"""

UI_POLL_MS = 80  # 主线程消费 UI 队列的轮询间隔
MAX_WORKERS = 8  # 并发下载线程数（界面可配置）
MIN_WORKERS = 1  # 并发下载线程数可配置最小值（钳制下限）
MAX_WORKERS_CAP = 32  # 并发下载线程数可配置最大值（钳制上限）
THUMB_SIZE = (96, 96)  # 下载完成缩略图尺寸
PREVIEW_SIZE = (56, 56)  # 链接行缩略图预览尺寸
MIN_PREVIEW_CONCURRENCY = 1  # 预览抓取并发下限
MAX_PREVIEW_CONCURRENCY = 8  # 预览抓取并发上限（语义独立于下载并发，勿复用 MAX_WORKERS_CAP）
PREVIEW_MAX_BYTES = 2 * 1024 * 1024  # 预览抓取单图字节上限（2MB），超限则跳过预览
MAX_PREVIEW_CACHE = 150  # 预览字节缓存上限默认值（避免几百张大图撑爆内存）；超出按 LRU 淘汰最旧项
MIN_PREVIEW_CACHE = 10          # 预览缓存上限可配置最小值
MAX_PREVIEW_CACHE_LIMIT = 2000  # 预览缓存上限可配置最大值（界面 Spinbox 上限）
THUMB_COLS = 3  # 缩略图网格列数

# ---------------- 增强选项默认值（v2）----------------
USE_UA_ROTATION = True   # 是否启用 User-Agent 轮换
RESPECT_ROBOTS = False    # 是否遵守 robots.txt（默认关闭，避免误伤正常抓取）
RESUME = False            # 是否开启断点续传（Range）
DELAY_MIN = 0.0           # 图片间礼貌延时下限（秒）
DELAY_MAX = 0.5           # 图片间礼貌延时上限（秒），随机取区间内值
PROXY = ""                # 代理：单代理 URL 或逗号分隔的代理池；为空表示不使用代理
