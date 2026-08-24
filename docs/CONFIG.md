# 配置参考（CONFIG）

> **配置唯一真相源：`config_schema.CrawlerConfig`（dataclass）。**
> 任何默认值、类型、钳制边界都以 `config_schema.py` 与 `constants.py` 为准；
> `config.py` 只负责与 `.crawlerrc` / JSON 文件 / Tk 控件的读写桥接，不再内联默认值。

配置持久化在仓库根目录的 `.crawlerrc`（JSON，被 `.gitignore` 忽略）；也可用界面「保存 / 加载配置」
导出 / 导入命名 JSON（导出**不含** `geometry` / `paned_ratio`，二者属于运行时布局）。

---

## 字段参考表（14 个字段）

来源逐字段核对：`config_schema.py` 的 `CrawlerConfig`（14 个 dataclass 字段） +
`constants.py` 的默认值常量 + `normalize()` 钳制逻辑。

| # | 字段 | 类型 | 默认值（来源） | 含义 | 取值约束 / 说明 |
|---|------|------|---------------|------|----------------|
| 1 | `url` | `str` | `""`（`CrawlerConfig` 默认） | 目标网页 URL | 任意 http/https 字符串；`from_mixin` 读取时 `.strip()`，`normalize()` 不清洗 |
| 2 | `save_dir` | `str` | `""`（`CrawlerConfig` 默认） | 图片保存目录 | 目录路径；空时 UI 默认 `downloaded_images/` |
| 3 | `workers` | `int` | `8`（`MAX_WORKERS`，constants.py） | 并发下载线程数 | 整数，`normalize()` 钳制 **[1, 32]**；UI Spinbox 1~32 |
| 4 | `preview_cache` | `int` | `150`（`MAX_PREVIEW_CACHE`，constants.py） | 预览字节缓存上限（驻留内存图片数） | 整数，钳制 **[`MIN_PREVIEW_CACHE`=10, `MAX_PREVIEW_CACHE_LIMIT`=2000]**；LRU 淘汰 |
| 5 | `theme` | `str` | `""`（`CrawlerConfig` 默认） | 主题名 | `""` / `"light"` / `"dark"` / `"system"`；**空串回退当前主题（即跟随系统）**；未知名回退当前主题 |
| 6 | `custom_theme` | `Optional[dict]` | `None` | 自定义配色（六主色 dict） | dict 或 `None`；非 `None` 时覆盖内置主题 |
| 7 | `proxy` | `str` | `""`（`PROXY`，constants.py） | 代理：单代理 URL 或逗号分隔代理池 | 空=不使用；多代理逗号分隔，按请求轮换 + 失败冷却（`ProxyRotator`） |
| 8 | `use_ua_rotation` | `bool` | `True`（`USE_UA_ROTATION`，constants.py） | 是否启用 User-Agent 轮换 | `True` / `False` |
| 9 | `respect_robots` | `bool` | `False`（`RESPECT_ROBOTS`，constants.py） | 是否遵守 robots.txt | `True` / `False`；**默认关闭**（避免误伤正常抓取）；开启才调用 `RobotsChecker` |
| 10 | `resume` | `bool` | `False`（`RESUME`，constants.py） | 断点续传（HTTP `Range`） | `True` / `False` |
| 11 | `delay_min` | `float` | `0.0`（`DELAY_MIN`，constants.py） | 礼貌延时下限（秒） | float；应 ≤ `delay_max` |
| 12 | `delay_max` | `float` | `0.5`（`DELAY_MAX`，constants.py） | 礼貌延时上限（秒） | float；随机取 `[delay_min, delay_max]` 区间值 |
| 13 | `geometry` | `str` | `""`（`CrawlerConfig` 默认） | 窗口几何（Tk geometry 串，如 `1280x720+100+100`） | 运行时布局；**含于 `.crawlerrc`，不含于导出 JSON** |
| 14 | `paned_ratio` | `Optional[float]` | `None`（`CrawlerConfig` 默认） | 左右分栏比例 | float∈(0,1) 或 `None`；运行时布局；**含于 `.crawlerrc`，不含于导出 JSON** |

---

## 默认值常量来源（`constants.py`）

| 常量 | 值 | 对应字段 |
|------|----|----------|
| `MAX_WORKERS` | `8` | `workers` |
| `MAX_PREVIEW_CACHE` | `150` | `preview_cache`（默认） |
| `MIN_PREVIEW_CACHE` | `10` | `preview_cache`（下限） |
| `MAX_PREVIEW_CACHE_LIMIT` | `2000` | `preview_cache`（上限） |
| `USE_UA_ROTATION` | `True` | `use_ua_rotation` |
| `RESPECT_ROBOTS` | `False` | `respect_robots` |
| `RESUME` | `False` | `resume` |
| `DELAY_MIN` | `0.0` | `delay_min` |
| `DELAY_MAX` | `0.5` | `delay_max` |
| `PROXY` | `""` | `proxy` |

---

## 钳制（normalize）行为

- `workers`：`int()` 转换失败回退 `MAX_WORKERS`，并钳制到 **[1, 32]**。
- `preview_cache`：`int()` 转换失败回退 `MAX_PREVIEW_CACHE`，钳制到 **[MIN_PREVIEW_CACHE, MAX_PREVIEW_CACHE_LIMIT]**。
- `delay_min` / `delay_max`：`float()` 转换失败回退 `DELAY_MIN` / `DELAY_MAX`。
- `theme`：缺省 / `None` / `""` 归为 `""`（运行时回退跟随系统）；未知主题名由 `ConfigMixin._apply_config_theme` 回退当前主题。
- `custom_theme` / `paned_ratio`：`None` 表示未设置。
- 未知键：被 `normalize()` 忽略（不写入 `CrawlerConfig`）。

---

## 与代码的核对结论

上表 14 个字段与 `config_schema.py` 中 `CrawlerConfig` 的 14 个 dataclass 字段**逐一一致**
（含 `geometry`、`paned_ratio`，二者为运行时布局字段，常在「增强选项」之外被忽略，特此单列）。
默认值与 `constants.py` 完全一致；钳制区间与 `normalize()` 源码一致。

> 注：任务初稿列出的「14 个字段」枚举只含 12 项（缺 `geometry` / `paned_ratio`），
> 本文档以代码实际字段为准补全为 14 项。
