# 更新日志（Changelog）

本项目遵循 [Keep a Changelog](https://keepachangelog.com/) 风格，版本号采用语义化版本。

## [14.1.0] - 2025-07-29

工程化收口版本（D6 / D9 / D10 / D12）。**配置唯一真相源收敛为 `config_schema.CrawlerConfig`**，
依赖改为哈希锁定，爬虫编排抽为纯函数，文档体系结构化。

### Added（新增）
- **D6 哈希锁定**：新增 `requirements.lock`（每个包钉死 `--hash=sha256:`，跨平台 wheel）；
  CI 安装步骤改为 `python -m pip install -r requirements.lock --require-hashes`。
- **D10 配置单一 schema**：新增 `config_schema.py`，`CrawlerConfig` dataclass 作为配置唯一真相源
  （14 个字段），统一默认值、类型转换与钳制（workers∈[1,32]、preview_cache∈[10,2000]、delay→float）；
  新增 `to_rc_dict` / `from_mixin` / `to_mixin` 桥接，`config.py` 删除重复手写字典。
- **D9 编排纯函数化**：新增 `crawl_orchestration.py`（仅标准库顶层 import，bs4 / requests 惰性导入），
  抽出 `parse_page_images` / `plan_download_tasks` / `resolve_from_preview_cache` /
  `new_preview_counter` / `record_preview_result`，可被纯单测覆盖。
- **D12 文档体系**：新增 `docs/` 文档集——RUNBOOK / CONTRIBUTING / CHANGELOG / CONFIG / ADR 索引；
  为 `crawler_core.ProxyRotator.next` 与 `RobotsChecker.can_fetch` 补齐公开 API docstring。
- 新增 ADR 索引 `docs/adr/README.md`，登记 ADR-0009（编排纯函数化）及撰写约定。

### Changed（变更）
- 依赖安装从 `requirements.txt`（无哈希）切换到哈希锁文件 `requirements.lock`（生产 / CI 统一）。
- CI 矩阵最低 Python 提至 **3.10**（锁文件解析后的依赖要求 3.10+），运行 `3.10 / 3.11 / 3.12`。
- 配置读写全面委托 `CrawlerConfig`（normalize / from_mixin / to_mixin），行为与原实现逐字节等价。
- 测试运行器统一为 **pytest**（pyproject 配置 `[tool.pytest.ini_options]`，CI 亦用 pytest），
  覆盖率门槛 `--cov-fail-under=45`。

### Fixed（修复）
- 消除配置默认值与钳制逻辑在 `constants.py` / `config.py` 两处重复、易遗漏的问题（收敛到单一来源）。
- 修复编排计算中「同名逻辑多处复制 + 必须起 GUI 才能测」的问题（抽纯函数后可无显示单测）。

---

## [2.0.0] - 历史版本（v2 增强，已在 README 详述）

> 以下为较早发布的 v2 反爬 / 代理 / 礼貌抓取增强，列出以补全历史；当前主线版本为 14.1.0。

### Added
- **代理支持**：单代理或逗号分隔代理池，按请求轮换（带失败冷却），规避 IP 频率封锁。
- **User-Agent 轮换**：内置真实浏览器 UA 池，每次请求随机轮换。
- **遵守 robots.txt**（可开关）：基于标准库 `urllib.robotparser` 按域名检查，默认关闭、fail-open 放行。
- **断点续传**：开启后用 HTTP `Range` 头从已下载部分继续，中途停止不浪费已下载字节。
- **礼貌延时**：每张图之间随机延时区间（秒），模拟人工节奏。
- 更广图片源解析（OG / Twitter / itemprop / JSON-LD / SVG / video poster / `<a>` 直链 / 更多懒加载属性）。
- 扩展名按魔数修正（依文件头校正扩展名）。
- 软封锁识别（200 但实为验证 / 拦截页时告警）。
- 连接池 + 自动重试（urllib3 Retry 挂载，429 / 5xx 指数退避）。

---

## 文档与代码不一致（已知，待收口）

- `pyproject.toml` 写 `requires-python = ">=3.7"`，但实测锁定依赖要求 **>=3.10**，CI 矩阵也从 3.10 起；
  **待办**：将 `requires-python` 对齐为 `">=3.10"`（同时修正 `requirements.lock` 头部注释）。
- 旧 README 安装写 `pip install -r requirements.txt`、测试写 `python -m unittest discover`，
  已分别与哈希锁文件 / pytest 不一致，本文档以代码与 CI 为准。
