# ADR-0010: v15 解耦主方向（引擎核心化 + 事件解耦 + 统计/策略纯模化）

**状态:** Accepted
**日期:** 2026-07-30
**作者:** Archi（系统架构师）
**关联技术债:** D9(ADR-0009 编排抽纯函数) · D10(CrawlerConfig 单一真相) · v14 mixin 拆分

---

## 背景

当前 ImageCrawlerApp(BaseApp, ThemeMixin, ConfigMixin, LinkPanelMixin, StatsMixin, CrawlMixin) 是典型 mixin 上帝对象（app.py:227）。纯逻辑已部分剥离（D9 编排纯函数、D10 配置 dataclass、crawler_core 纯模块），但核心爬取编排仍与 App 实例/UI 队列强绑定（crawl.py 旧持 self.ui_queue/self.stop_event/self.stat，统计态经旧 `app.stat` + `stat_lock` 缓存），统计计算与控件写绑死（stats.py:132-167），跨 Mixin 直接互调无事件总线（linkpanel.py:67/187、app.py:577、crawl.py:374/378）。结果是爬虫无法作为库/CLI 运行、核心逻辑须靠 GUI mock 单测、隐式 self.* 契约回归面大。该阶段的统计/事件耦合已由 v15.0 的 StatAccumulator + CrawlEvents 解耦（见文末「v15.0 落地记录」）。

## 决策

v15 按三个阶段推进解耦，沿用 D9/D10「纯函数/单一真相/惰性导入」范式，每次抽离须逐字节等价：

1. v15.0 地基：统计纯模化（StatAccumulator + compute_progress）、两处硬编码钳制收口为命名常量、引入 CrawlEvents 事件总线让逻辑层不再持有 UI 引用。
2. v15.1 核心：把 crawl.py 编排抽为 CrawlerEngine（依赖 CrawlerConfig + CrawlEvents + StatAccumulator + crawler_core），CrawlMixin 退化为薄适配器；并行把 v2 增强收口为 CrawlPolicy。（已落地 2026-07-30）
3. v15.2 收尾（可选）：headless/CLI 入口；config_schema.to_mixin 的控件写移回 config.py。

### (b) 统计纯模化（StatAccumulator）

新增零 tkinter 依赖的纯类 `StatAccumulator`（自管 `bytes/live_bytes/start/total/completed/success` 计数与内部单把 `threading.Lock`，替代旧 `app.stat_lock` + `app.stat` 字典，结构对齐旧 `crawl.py:270-277` 的计数初始化），与旧 `stats.py:36-39` 的 `live_bytes` 回调、`stats.py:136-140` 的加锁快照读完全逐字节等价（v15.0 已落地于 `stats_core.py`，见文末「v15.0 落地记录」）。四方法 API（务必按此实现，否则丢计数）：

- `add_live(n)`：对应 per-chunk 进度回调（`crawl.py:323` 传入 `progress_callback=self._on_live_bytes` → `stats.py:39`）只加 `live_bytes`（实时显示用，允许误差）。
- `record_success(n)`：对应下载成功分支（`crawl.py:335-338`）`success += 1; bytes += n; live_bytes += n`。
- `mark_completed()`：对应 `finally` 内（`crawl.py:351`）`completed += 1`。
- `snapshot()`：经内部锁返回当前计数一致拷贝（等价于旧 `stats.py:136-140` 的 `with stat_lock` 读段），供 `compute_progress(snapshot)` 计算 pct/speed/eta。

下载 worker 经 `accumulator` 调 `add_live`/`record_success`/`mark_completed`（不再直接写 `app.stat`）；`_update_stats_display`（`stats.py:132-167`）退化为「`snapshot()` → `compute_progress` → 写控件」三行。

### (a) 线程生命周期硬约束（必须随引擎迁移，否则重现老 bug）

`CrawlerEngine` 须**自管** `stop_event` 与 `preview_executor`，把 `crawl.py` 中两处历史修复**原样**迁过去（行号已核对）：

- 每次 analyze / download 操作**入口** `stop_event.clear()`：`crawl.py:69`（`_analyze_worker` 开头）、`:215`（`download_selected` 开头）；
- 每次 download **finally** `stop_event.clear()`：`crawl.py:390`（`_download_worker` finally）；
- `preview_executor` 取消：`crawl.py:159`（预览循环 break 时 `shutdown(wait=False, cancel_futures=True)`）、`:242`（`stop_crawl` 内）。

原 `stop_crawl` 的"停止"语义改为 `engine.request_stop()`（置位引擎自管 `stop_event` 并按需 `preview_executor.shutdown(...)`）。

### (c) UI↔逻辑事件解耦（CrawlEvents 硬约束）

**硬约束（CrawlEvents GUI 适配器）**：GUI 版 `CrawlEvents` 适配器**只做 `ui_queue.put`、零 Tk 访问**——任何 Tk 控件操作必须发生在主线程 `_poll_ui`（`app.py:553-578`）消费队列时，绝不可在 worker 线程经适配器直碰 Tk（否则冻结/崩溃）。

## 备选方案

- A. 维持 mixin 结构、只继续抽纯函数（最小改动）：可测试性提升有限，无法支持 headless/库化，不解决 H3/H4/H5 隐式耦合。否决。
- B. 一次性大重写（引入 DI 容器/重型架构）：投入大、回归风险高、与当前渐进式 remediation 节奏不符。否决。
- C. 本 ADR 的渐进三阶段：在可测试性/可复用性与风险/成本间取得平衡。采纳。

## 后果

- 正面：爬虫可库/CLI 运行；统计/编排/配置纯逻辑 100% 可单测；UI 与逻辑依赖方向单向化；CrawlerConfig 字段集合不变 → 现有 .crawlerrc/导出 JSON 完全兼容；v2 行为不变（仅内部构造方式变）。
- 负面/风险：事件总线与引擎引入间接层（复杂度↑）；爬取链路回归面最大（须保留集成冒烟+行为等价断言）；策略化须克制（CrawlPolicy dataclass 而非重 Strategy 类族），防过度设计；config_schema.to_mixin 残留控件写（H6）留待 v15.2 清理。

## 风险

- 事件总线与引擎引入间接层（复杂度↑）；
- 爬取链路回归面最大（须保留集成冒烟+行为等价断言）；
- 策略化须克制（CrawlPolicy dataclass 而非重 Strategy 类族），防过度设计；
- config_schema.to_mixin 残留控件写（H6）留待 v15.2 清理。

## 测试建议

- (b) `StatAccumulator` 单测须覆盖四方法对 `crawl.py:270-277` 的逐字节等价：`add_live` 只动 `live_bytes`；`record_success(n)` 使 `success/bytes/live_bytes` 同步 +n；`mark_completed` 使 `completed += 1`；`snapshot` 在持锁下返回一致拷贝（对照 `stats.py:36-39`/`136-140`）。
- (c) 新增 CrawlEvents GUI 适配器护栏测试：非主线程调用适配器方法，断言 `ui_queue` 增长且无异常（守住「仅 `ui_queue.put`、零 Tk 访问」硬约束）。
- (a) `CrawlerEngine` 单测须断言 stop_event 生命周期：每次操作入口被 clear（对照 `crawl.py:69`/`:215`）、finally 复位（`:390`）、preview 取消路径触发 `preview_executor.shutdown`（对照 `:159`/`:242`）；并验证 `engine.request_stop()` 等价原 `stop_crawl` 语义。

---

## v15.0 落地记录

**状态变更：** 本 ADR 由 `Proposed` 转为 `Accepted`（v15.0「地基」阶段已落地，尚未提交）。
**落地日期：** 2026-07-29

### 落地内容（v15.0 地基）

- `stats_core.py`（新建，零 tkinter 依赖）：`StatAccumulator`（自管单把内部 `threading.Lock` + 计数，替代旧 `app.stat_lock`/`app.stat`）+ `compute_progress` 纯函数。
- `crawl_events.py`（新建，零 tkinter 依赖）：`CrawlEvents` Protocol（8 方法，无 `on_` 前缀）+ `GuiCrawlEvents` 适配器（仅 `ui_queue.put`，零 Tk 访问）+ `NullCrawlEvents`（空操作）。
- `constants.py`：新增 `MIN_PREVIEW_CONCURRENCY=1`、`MAX_PREVIEW_CONCURRENCY=8`（语义独立于下载并发的 `MIN_WORKERS`/`MAX_WORKERS_CAP`）。
- `stats.py`：移除 `stat_lock`/`stat`，改用 `self.accumulator`；`_on_live_bytes` 改调 `accumulator.add_live`；`_update_stats_display` 改用 `compute_progress`。
- `crawl.py`：改用 `accumulator.start_run`/`record_success`/`mark_completed`/`snapshot`/`reset`；`preview_progress` 改经 `self.crawl_events` 走线。
- `app.py`：创建 `StatAccumulator` + `GuiCrawlEvents(ui_queue)`，移除 `stat_lock`/`stat`。
- 测试适配：`test_smoke.py`、`test_main.py` 已更新（stat→accumulator 断言、fake app 补 `crawl_events`）。

### 验证结论

- **代码（Cody）**：189 基线测试通过，实现自验完成。
- **测试（Tessa）**：全量 222 项（189 + 33 新增）通过，0 失败 0 错误；新增 `tests/test_stats_core.py`（20 例）、`tests/test_crawl_events.py`（13 例）；覆盖率 `stats_core.py` 100%（62 stmts 0 miss）、`crawl_events.py` 100%（47 stmts 0 miss）。
- **SRE（Rex）**：线程安全审计通过（单锁、写全在临界区、snapshot 一致、mark_completed 原子单调递增）；headless 就绪（零 tkinter 依赖，无 DISPLAY 下 import 验证通过）；2 条非阻塞观察（`stop` 路径日志计数可能略低于真实值，与旧版等价；留作 v16 顺手项）。
- **行为等价**：下载成功 / 停止 / 预览全流程行为逐字节等价保持。

## v15.1 落地记录

**状态变更：** v15.1「核心」阶段已落地（尚未提交）；ADR 状态维持 `Accepted`。
**落地日期：** 2026-07-30

### 落地内容（v15.1 核心）

- `crawler_engine.py`（新建，零 tkinter 依赖）：`CrawlerEngine` 自管 `stop_event`/`preview_executor`；方法 `analyze`/`download`/`request_stop`/`_fetch_previews_blocking`/`_preview_one`；对 `crawler_core` 仅模块属性访问；`analyze`/`download` 首句 `stop_event.clear`；`download` finally 顺序 `session.close` → 持锁清 `preview_cache` → `events.state("ready")` → `stop_event.clear`；预览 break 路径 `shutdown(wait=False, cancel_futures=True)`、finally `shutdown(wait=True)` + `executor=None`。
- `config_schema.py`：末尾新增 frozen dataclass `CrawlPolicy`（7 字段 `proxy`/`use_ua_rotation`/`respect_robots`/`resume`/`delay_min`/`delay_max`/`workers` + `from_config`/`proxy_list`/`delay_range`，逐字节复刻 v2 行为）；`CrawlerConfig` 零改动。
- `crawl.py`：退化为薄 `CrawlMixin`（保留 `_open_file`/`browse_directory`/`analyze_page`/`download_selected`/`stop_crawl` 的 UI 前置；删除 4 个 worker 方法；import 收缩）；`app.py` 在 accumulator 之后建 `self.engine=CrawlerEngine(...)`，删除 `self.stop_event`/`self.preview_executor`；`_poll_ui` 零改动。
- 测试适配：`test_smoke.py`、`test_main.py` 已按 R2/R1 修正（engine.stop_event 断言、fake app 改直接构造 CrawlerEngine）。

### 验证结论

- **代码（Cody）**：实现自验通过；全量 pytest 由 222 → **324 passed**（新增 `tests/test_crawler_engine.py` 60 函数/102 用例），0 失败 0 错误。
- **测试（Tessa）**：覆盖率 `crawler_engine.py` **100%**、`config_schema.py`（含 CrawlPolicy）**100%**、`stats_core.py` **100%**；R7 钳负、R8 时序等契约开箱验证通过，无迫改源码问题。
- **SRE（Rex）**：线程安全审计 PASS（INV-3 逐条比对：stop_event/preview_executor 生命周期、preview_cache 跨文件锁纪律、request_stop 等价性 R4）；headless 就绪 PASS（零 tkinter 依赖，无 DISPLAY + tkinter 毒化下 import + 端到端行为 + 零残留线程实测通过）；1 处 P3 一致性遗留（linkpanel.py:103 无锁读 preview_cache，属 v15.0 既有、非本次引入，挂 v15.2）。
- **行为等价**：v2 行为、CrawlerConfig 字段集、ui_queue 消息形状/顺序、下载成功/停止/预览全流程表现与 v15.0 逐字节一致（INV-1~5）。

### 下一步

- **v15.2（仅剩阶段，可选）**：headless/CLI 入口；`config_schema.to_mixin` 控件写清理（H6）；`linkpanel.py:103` 加锁（P3 一致性遗留）。

> 至此 ADR-0010 三阶段中 v15.0、v15.1 均已落地，**v15.2 为仅剩阶段**（可选收尾）。
