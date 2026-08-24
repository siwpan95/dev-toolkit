# ADR-0009: 爬虫编排抽纯函数（crawl.py → crawl_orchestration.py）

**状态:** Accepted
**日期:** 2025-07-29
**作者:** Archi（系统架构师）
**关联技术债:** D9（已完成，同系列 D10 配置单一 schema 沿用本 ADR 的「纯函数 / 单一真相」思路）

---

## 背景

`CrawlMixin`（`crawl.py`）在多次迭代中累积了大量「可独立测试的计算逻辑」直接内联在
GUI 方法里：网页解析、下载文件名规划、预览计数、预览缓存查表、断点续传路径分配等。
这些逻辑被夹在「线程编排 + Tk 控件 + ui_queue 上报」之间，导致：

- 无法在无显示 / 无网络的纯 Python 环境下单测，必须起 GUI + 伪造线程；
- 同一类计算逻辑（如文件名非法字符清理规则）在多处重复，修改易遗漏；
- 第三方依赖（`bs4` / `requests`）在模块顶层 import，使整个 `crawl.py` 必须能
  解析这些依赖才能被 import，不利于隔离测试与懒加载。

目标：把「纯计算 / 纯查表」部分从 `CrawlMixin` 抽离到独立、无 Tk 依赖的
`crawl_orchestration.py`，让 `CrawlMixin` 只保留线程编排与 UI 桥接，计算逻辑可单测。

---

## 决策

新增 **`crawl_orchestration.py`** 作为纯函数层，顶层只 import 标准库
（`os` / `re` / `urllib.parse`）；`crawler_core` 与 `bs4` 采用「函数内惰性导入」
（`parse_page_images`、`plan_download_tasks` 各自在需要时 import），从而保证该模块
即使运行环境没有 `bs4` / `requests` 也能被成功 import，且完全不依赖 Tk。

`CrawlMixin` 改为调用这些纯函数，不再内联对应计算。

---

## 纯函数清单

| 函数 | 签名 | 抽自（CrawlMixin 原内联位置） | 说明 |
|------|------|------|------|
| `parse_page_images` | `(html: str, base_url: str) -> (list[str], bool)` | `_analyze_worker` 的「抓取后处理」段 | 组合 `looks_blocked` + `extract_image_urls`，返回 (图片链接, 软封锁标志) |
| `plan_download_tasks` | `(img_urls, save_dir, resume) -> list[(url, idx, filepath)]` | `_download_worker` 的文件名规划段 | `resume=True` 用原始文件名（非法字符替换）；`resume=False` 委托 `get_unique_filename` 去重重编号 |
| `resolve_from_preview_cache` | `(cache, url) -> Optional[bytes]` | `_download_worker` 的预览缓存查表段 | 命中返回字节，未命中返回 None；锁由调用方持有 |
| `new_preview_counter` | `() -> dict` | `_fetch_previews_blocking` | 返回 `{done:0, ok:0, skip:0}` 计数器 |
| `record_preview_result` | `(counter, ok: bool) -> (done, ok, skip)` | `_preview_one` 的计数段 | 确定性累加计数并返回三元组供 UI 上报 |

---

## 重构点

- `_analyze_worker`：原 `BeautifulSoup(...)` + `looks_blocked` + `extract_image_urls`
  三行组合，替换为 `urls, blocked = crawl_orchestration.parse_page_images(resp.text, url)`。
- `_download_worker`：原文件名分配循环，替换为
  `tasks = crawl_orchestration.plan_download_tasks(img_urls, save_dir, resume)`；
  预览字节复用改为 `raw = crawl_orchestration.resolve_from_preview_cache(self.preview_cache, img_url)`
  （仍在 `preview_cache_lock` 保护下）。
- `_fetch_previews_blocking` / `_preview_one`：计数器构造与累加改为
  `new_preview_counter()` / `record_preview_result(...)`，返回三元组后照旧 `ui_queue` 上报。

---

## 等价性

逐字节等价证据（函数 docstring 的「抽自 …」一节保留完整原代码片段对照）：

- 文件名非法字符清理规则 `_ILLEGAL_CHAR_RE = re.compile(r'[\\/*?:"<>|]')` 与
  原 `_download_worker` 内联 `re.sub(r'[\\/*?:"<>|]', "_", base)` 正则一致；
  `resume=False` 仍走 `crawler_core.get_unique_filename`（含去重 / 重编号），与旧行为一致。
- `record_preview_result` 的累加顺序（`done → ok / skip → 返回三元组`）与原
  `_preview_one` 在 `counter_lock` 内的逻辑完全一致。
- `parse_page_images` 仅做「先 `looks_blocked` 再 `extract_image_urls`」的组合，
  不引入任何新的清洗 / 排序，输出顺序由 `extract_image_urls` 决定（与原一致）。
- 锁 / 队列 / 线程边界未移动：纯函数内部不触碰任何共享状态，调用方加锁与上报点不变。

---

## 后果

- **正面**：编排逻辑可被纯单测覆盖（`tests/test_crawl_orchestration.py`）；
  模块间依赖更清晰；为后续 D10「配置单一 schema」、配置层纯函数化铺路。
- **中性**：`resume=False` 分支会惰性 import `crawler_core` 并读文件系统
  （非严格无 IO），但 import 受 `if not resume` 守卫，仅在该分支发生一次；
  `resume=True` 路径完全纯标准库，无需任何第三方依赖即可单测。

---

## 风险

- 惰性导入分散在两个函数内，若未来新增依赖需同步更新 docstring 的「依赖」说明；
- 纯函数与 Mixin 间的契约（如 `tasks` 的 `(url, idx, filepath)` 三元组顺序）靠
  命名与 docstring 约束，建议保持 `test_crawl_orchestration.py` 覆盖边界值。

---

## 测试建议

- 为 5 个纯函数各写单测：
  - `parse_page_images`：正常 HTML、无图 HTML、疑似封锁页（blocked=True）；
  - `plan_download_tasks`：`resume=True`（原始文件名、filename 兜底、非法字符替换）、
    `resume=False`（去重重编号、与 `get_unique_filename` 对齐）；
  - `resolve_from_preview_cache`：命中 / 未命中；
  - `new_preview_counter` / `record_preview_result`：ok / skip 累加与三元组返回。
- `CrawlMixin` 的线程编排仅做集成级冒烟（避免重复覆盖已被纯函数单测覆盖的逻辑）。

---

## 注记

- 本 ADR 与 D10（配置单一 schema，见 `config_schema.py` 及后续 ADR-D10）同属
  「单一真相 / 纯函数化」系列重构：D9 收敛「编排计算」，D10 收敛「配置默认值与钳制」。
- `crawl_orchestration.py` 的「惰性导入 + 顶层仅标准库」范式，是后续把其它 Mixin 中
  可测逻辑抽离的推荐模板。
