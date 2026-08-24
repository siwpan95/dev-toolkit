# 贡献指南（Contributing）

感谢参与 **photo-crawler** 的维护。本文档说明从开发环境到合入的代码贡献流程。

---

## 1. 开发环境搭建

```bash
git clone <repo> && cd photo
python -m pip install -r requirements.lock --require-hashes   # 运行依赖（哈希锁定）
python -m pip install pytest pytest-cov                       # 测试依赖
xvfb-run --auto-servernum python -m pytest                    # 验证环境可跑测试
```

- 最低 Python **3.10**（详见 [RUNBOOK](RUNBOOK.md)「前置条件」与「已知不一致」）。
- 依赖改动**必须**同步更新 `pyproject.toml` 并重新生成 `requirements.lock`
  （`python -m piptools compile --generate-hashes --extra dev pyproject.toml -o requirements.lock`），
  锁文件需保持 `--hash=sha256:` 完整性。

---

## 2. 分支约定

- 主分支：`main`（保护分支，需 PR + CI 通过）。
- 功能 / 修复分支命名：`feat/<简短描述>`、`fix/<简短描述>`、`chore/<简短描述>`、
  `docs/<简短描述>`，例如 `feat/proxy-cooldown-tune`、`docs/adr-index`。
- 工程化收口类改动沿用 `D<n>` 编号（如 D6 哈希锁定、D9 编排纯函数化、D10 配置单一 schema、
  D12 文档体系），分支 / PR 标题带 `D<n>` 便于追踪。

---

## 3. 测试要求

- **全部改动必须跑通全量 pytest**：`python -m pip install pytest && python -m pytest`。
- **新增代码必须补单元测试**：纯逻辑（解析 / 下载 / 配置 / 编排）放 `tests/` 对应文件；
  GUI 冒烟放 `test_smoke.py`。
- 纯函数优先放在无 Tk 依赖的模块（`crawler_core.py` / `crawl_orchestration.py` /
  `config_schema.py`），便于无显示环境单测。
- 覆盖率门槛：CI `--cov-fail-under=45`；显著新增逻辑应不低于此线，并尽量提高边界覆盖。
- 锁文件 / 依赖改动需确保 CI 哈希校验通过。

---

## 4. 文档更新要求

- 改动**用户可见行为 / 配置项 / 公共 API** 时，必须同步更新对应文档：
  - 配置字段增删改 → 更新 [CONFIG.md](CONFIG.md)（与 `CrawlerConfig` 单一真相源一致）；
  - 安装 / 运行 / 排查变化 → 更新 [RUNBOOK.md](RUNBOOK.md)；
  - 架构 / 设计决策 → 新增 [ADR](adr/README.md) 并在索引登记；
  - 版本号变化 → 更新 `pyproject.toml` 的 `version` 与 [CHANGELOG.md](CHANGELOG.md)。
- 公共 API（如 `crawler_core` 的 `ProxyRotator` / `RobotsChecker`）缺少 docstring 必须补齐。
- 文档与代码冲突时，**以代码为真相**，并即时修正文档（不要留「文档说一套代码做一套」）。

---

## 5. 提交规范（Commit）

项目采用**「一次性提交（squash / single-commit）」风格**：一个逻辑改动尽量收敛为单个清晰 commit，
避免中间噪音提交；通过 PR 合入时优先 squash merge。

- 提交信息用**祈使句**，首行 ≤ 72 字，概括「做了什么」；必要时空一行后补充「为什么」与「影响范围」。
- 推荐前缀（与分支命名呼应）：`feat:` / `fix:` / `refactor:` / `docs:` / `test:` / `chore:` / `build:`。
- 示例：
  - `docs: 补齐 CrawlerConfig 配置参考与 ADR 索引（D12）`
  - `fix: 钳制 workers/preview_cache 超出范围值（D10）`
  - `build: 引入 requirements.lock 哈希锁定（D6）`
- 提交**不要**包含 `.crawlerrc`、`.coverage`、`downloaded_images/` 等已被 `.gitignore` 忽略的产物。

---

## 6. PR 流程

1. 从 `main` 切出 `feat/fix/...` 分支，完成改动并自测 pytest 通过。
2. 更新相关文档（见第 4 节）与 CHANGELOG（若涉及发布版本）。
3. 发起 PR，标题带 `D<n>`（如适用），描述「动机 / 改动 / 测试 / 文档」。
4. 等待 CI（哈希安装 + 多版本 Python + 覆盖率）通过、必要时 code review。
5. 合入采用 squash，保持 `main` 历史干净。
