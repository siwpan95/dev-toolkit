# 运行手册（Runbook）

> 适用范围：运维 / 使用者在本地或 CI 中安装、运行、排查本工具。
> 配套：配置参考 [CONFIG.md](CONFIG.md) · 贡献指南 [CONTRIBUTING.md](CONTRIBUTING.md) · 更新日志 [CHANGELOG.md](CHANGELOG.md)

**photo-crawler** 是一个纯 Tkinter 桌面应用（无 Web 服务、无后端），核心逻辑位于 `crawler_core.py` /
`crawl_orchestration.py`（无 GUI 依赖，可测试）。本手册覆盖：安装、启动、首次配置、故障排查、跑测试。

---

## 0. 前置条件

| 项 | 要求 | 说明 |
|----|------|------|
| Python | **>= 3.10**（实测锁定依赖要求 3.10+） | ⚠️ `pyproject.toml` 当前写 `requires-python = ">=3.7"`，**与实测不符**，请按 3.10 准备环境，并见下方「已知不一致」。 |
| Tcl/Tk | 运行期必需 | Windows / macOS 通常自带；Linux 需 `sudo apt install python3-tk`。 |
| 网络 | 抓取目标站点需可访问 | 代理 / UA 轮换见 [CONFIG.md](CONFIG.md)。 |
| 显示 | 桌面 GUI 需图形会话 | CI 用 `xvfb` 虚拟显示跑 GUI 冒烟。 |

---

## 1. 安装（哈希锁定）

生产与开发**统一使用哈希锁文件** `requirements.lock`（由 `pyproject.toml` 派生，每个包钉死 sha256）：

```bash
python -m pip install --upgrade pip
python -m pip install -r requirements.lock --require-hashes
```

- `--require-hashes` 强制校验每个包的 sha256，防止供应链投毒（D6 收口）。
- 需要开发依赖（pytest / pytest-cov，跑测试用）时，额外安装 dev extra：

```bash
python -m pip install -r requirements.lock --require-hashes
python -m pip install "photo-crawler[dev]"   # 或单独：pip install pytest pytest-cov
```

> ⚠️ 旧文件 `requirements.txt` 仅列 3 个运行依赖、无哈希，**不要用于生产安装**，仅作快速参考。
> 锁文件重新生成（需联网）：
> `python -m piptools compile --generate-hashes --extra dev pyproject.toml -o requirements.lock`

---

## 2. 本地运行（启动主窗口）

本工具是桌面 GUI，从 `main.py` 启动 Tk 主窗口：

```bash
python main.py
```

启动后会打开 Tk 主窗口（`ImageCrawlerApp`），按 README「使用」一节操作：填 URL → 选保存目录 →
「分析网页」→ 勾选图片 →「下载选中」。

- 无图形会话（如服务器）无法直接运行 GUI；CI 用 `xvfb-run` 包裹以跑 GUI 冒烟测试。
- 修改代码后无需重新安装，直接重跑 `python main.py` 即可。

---

## 3. 首次运行 / 配置文件 `.crawlerrc`

- 首次启动会在仓库目录生成 `.crawlerrc`（JSON，已被 `.gitignore` 忽略），自动持久化：
  URL、保存目录、并发线程数、预览缓存上限、主题 / 自定义配色、窗口几何、分栏比例，以及
  v2 增强项（代理 / UA 轮换 / robots / 断点续传 / 礼貌延时）。
- 配置**唯一真相源**是 `config_schema.CrawlerConfig`（见 [CONFIG.md](CONFIG.md)）。
  字段含义 / 默认值 / 约束以该表为准，不要手改 `.crawlerrc` 的键名。
- 也可用界面「保存配置 / 加载配置」导出 / 导入命名 JSON（导出不含窗口几何与分栏比例，
  二者属于运行时布局）。
- 想恢复默认：删除 `.crawlerrc` 后重启即回到内置默认值；或界面「选项」面板用「恢复默认」按钮。

---

## 4. 常见故障排查

### 4.1 依赖装不上 / 解析失败
- **现象**：`pip install -r requirements.lock` 报 `THESE PACKAGES DO NOT MATCH THE HASHES` 或找不到包。
- **排查**：
  - 先升级 pip：`python -m pip install --upgrade pip`（旧 pip 对 `--require-hashes` 支持不全）。
  - 确认 Python 版本 >= 3.10；锁文件含跨平台 wheel，但解析后的依赖要求 3.10+。
  - 网络受限时检查是否能访问 PyPI；代理环境先 `export HTTPS_PROXY=...` 再装。
  - 仍失败：在能联网的开发机重新生成锁文件后提交；或临时退回 `requirements.lock` 调试——若 `--require-hashes` 安装失败，可暂时去掉哈希校验定位问题，但优先修锁文件本身（不要退回无哈希的旧 txt）。

### 4.2 CI 哈希校验失败
- **现象**：CI 安装步骤 `python -m pip install -r requirements.lock --require-hashes` 失败
  （`Hash does not match` / `No matching distribution found`）。
- **排查**：
  - 通常是锁文件与 PyPI 实际发布哈希不一致（上游重发 wheel、或锁文件生成环境不同）。
  - 在能联网的开发机重新生成锁文件后提交；CI 不应手动编辑锁文件的哈希。
  - 确认 `pyproject.toml` 的依赖范围与锁文件一致（改了 pyproject 必须重新 compile）。

### 4.3 主题 / 配置回退
- **现象**：主题显示不对、或启动后配置「没生效 / 回到了默认」。
- **排查**：
  - 未知主题名会回退到「当前主题」（即跟随系统）；在 [CONFIG.md](CONFIG.md) 的 `theme` 字段只用
    `""` / `light` / `dark` / `system`。
  - `workers` 被钳制到 [1,32]、`preview_cache` 钳制到 [10,2000]，超出范围的值会被自动修正，属正常。
  - 配置损坏：删除 `.crawlerrc` 让其重建（损坏的 JSON 会被安全忽略并回退默认）。
  - 自定义配色不生效：确认 `custom_theme` 是合法六主色 dict；为空 / None 时使用内置主题。

### 4.4 GUI 起不来（Tk 缺失）
- **现象**：`python main.py` 报 `ModuleNotFoundError: No module named '_tkinter'` 或 Tk 初始化失败。
- **排查**：安装 Tcl/Tk（Linux：`sudo apt install python3-tk`；Windows / macOS 一般自带）。
  CI 用 `xvfb-run --auto-servernum python -m pytest` 提供虚拟显示。

---

## 5. 从源码跑测试

测试运行器为 **pytest**（pyproject 已配置 `[tool.pytest.ini_options]`，CI 亦用 pytest）：

```bash
# 1) 装开发依赖（pytest / pytest-cov）
python -m pip install pytest pytest-cov
#    或从锁文件装全量（含 dev）：python -m pip install -r requirements.lock --require-hashes

# 2) 跑全量测试（Linux/macOS 桌面可直接跑；无显示环境用 xvfb 提供虚拟显示）
python -m pytest            # 简单模式
xvfb-run --auto-servernum python -m pytest --cov=. --cov-report=term-missing   # 带覆盖率
```

- 测试目录 `tests/`：`test_crawler.py`（`crawler_core` 纯逻辑）、`test_main.py`（主题 / 配置 / 格式化）、
  `test_crawl_orchestration.py`（D9 抽出的纯函数）、`test_smoke.py`（GUI 冒烟，需 Tk + 显示）。
- 覆盖率门槛：CI 设 `--cov-fail-under=45`，低于此值 CI 失败。
- ⚠️ 旧 README 的「`python -m unittest discover`」已过时，统一用 pytest（见 CHANGELOG 不一致说明）。

---

## 6. 相关文档

- [CONFIG.md](CONFIG.md) — 配置项完整参考（CrawlerConfig 单一真相源）
- [CONTRIBUTING.md](CONTRIBUTING.md) — 贡献流程与规范
- [CHANGELOG.md](CHANGELOG.md) — 版本更新记录
- [adr/README.md](adr/README.md) — 架构决策记录（ADR）索引
- [../README.md](../README.md) — 项目总览与功能特性
