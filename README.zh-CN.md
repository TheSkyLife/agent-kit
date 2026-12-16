# agent-kit

[![CI](https://github.com/TheSkyLife/agent-kit/actions/workflows/ci.yml/badge.svg)](https://github.com/TheSkyLife/agent-kit/actions/workflows/ci.yml)
[![License: GPL v3](https://img.shields.io/badge/License-GPLv3-blue.svg)](LICENSE)
[![Python 3.10+](https://img.shields.io/badge/python-3.10%2B-blue.svg)](pyproject.toml)

[English](README.md) | [简体中文](README.zh-CN.md)

**轻量、跨平台、跨工具的个人/团队 AI Agent 开发元仓库框架。**
核心理念：**不教 Agent 记文件名，只教它记交接与规则**——零向量库、仅 2 个运行时依赖（`mcp`、`pyyaml`）、Windows / macOS / Linux 全平台原生支持。

---

## 为什么做 agent-kit？

日常同时使用 Claude Code、Codex、Antigravity、DeepSeek harness、Workbuddy、Pi、Grok CLI、Hermes、MiniMax Code 等多款 AI 编程工具时，最容易遇到两大痛点：
1. **规则四散不同步**：改一条代码规范，要在多个项目、多款工具里手工复制粘贴。
2. **跨工具 / 跨机器上下文断层**：从规划工具切到编码工具，或从公司电脑换回家里电脑，每次都要人肉复述方案和进度。

`agent-kit` 用**“零命令 + 零文件名”**架构一次解决：

```text
[交互层]  Claude Code / Codex / Antigravity / DeepSeek / Workbuddy / Pi / Grok / Hermes / MiniMax
                                   │  (标准 MCP 协议 + AGENTS.md / CLAUDE.md)
                                   ▼
[网关层]  agent-kit MCP 服务（9 工具） +  Git 钩子（pre-commit / post-commit / post-merge）
                                   │  (确定性 Python 编译引擎)
                                   ▼
[资产层]  agent-kit Git 元仓库（core/ + packs/ + skills/ + adapters/，local/ 物理隔离）
```

### 与常见方案对比

| 维度 | 静态 `AGENTS.md` 模板 | 单厂商工具插件 | 重型向量记忆框架 | **agent-kit** |
| :--- | :---: | :---: | :---: | :---: |
| 多端规则同步 | 手动复制 | 绑定单一工具 | 部分支持 | **Git 钩子后台自动编译推送** |
| 运行依赖 | 无 | 依赖特定工具 | 向量库 + Embedding + 守护进程 | **仅 2 个依赖（`mcp`、`pyyaml`）** |
| 上下文开销 | 容易越写越长 | 视插件而定 | 检索结果不稳定 | **常驻入口 ≤ 150 行 + `get_rules` 按需加载** |
| 跨工具 / 多机接力 | 无 | 无 | 概率召回 | **确定性 `.agent-state/` + Git 自动同步** |
| 无 MCP 降级 | 支持 | 不支持 | 不支持 | **纯 Markdown + CLI 完整降级兜底** |

---

## 9 个内置 MCP 工具（全自然语言驱动）

| MCP 工具 | 日常自然语言说法 | 底层黑盒动作 |
| :--- | :--- | :--- |
| `init_project` | “给当前项目接入我的框架” | 识别技术栈、登记项目、生成多端入口与规则目录，并可指定 **`state_sync`**（`local`/`tracked`/`external`）决定 `.agent-state/` 是否随业务项目入库共享，默认 `local` 单机私有 |
| `get_handoff` | “继续刚才的任务 / 开始盲审” | 按阶段状态机做 MCP 视图过滤（`ready_for_review` 时过滤 `HANDOFF.md`），返回 `task_id`、`review_request_id`、`review_version` 与实时证据状态 |
| `save_handoff` | *（阶段收尾 / 提审时触发）* | 带跨进程锁原子追加交接（切换 `task_id` 自动归档旧交接与审查）；禁止直接设为 `done`（人工结束用 `closed_by_human` + `reason`）；进入 `ready_for_review` 时仅采 Git 现场并核验证据 |
| `collect_evidence` | “跑一下测试并采集客观证据” | 显式执行项目校验命令，前后采集代码指纹与真实退出码/耗时，写入带摘要校验的 `EVIDENCE.md` / `EVIDENCE.json` |
| `submit_review` | “提交盲审结论” | 仅限 `ready_for_review` 阶段提交，强制校验 `task_id`、`review_version`、`review_request_id` 与证据状态；`approve` 须证据为 `valid`；超轮次触发 `needs_human` 熔断 |
| `get_rules` | “按我们的 FastAPI 规范写接口” | 查轻量索引 `INDEX.md`，按需返回规范及可选内联 `golden/` 黄金样本 |
| `run_on_linux` | “去 WSL / 远端 Linux 跑一下测试” | 自动映射路径、拦截高危命令，返回退出码与精简报错摘要 |
| `record_lesson` | “记住这个坑，以后 Python 别再犯” | 防泄漏扫描 → 归档到 `core/` 或 `packs/` → 刷新索引 → 提交并推送全项目 |
| `doctor_check` | “检查一下框架环境状态” | 校验 LF 换行符、`local/` 隔离、钩子权限、WSL/SSH 连通性与同步冲突 |

> **盲审与证据闭环说明**：标准流程为 `save_handoff(task_id=..., phase="implementing")`（首次任务或切换任务时先锁定 `task_id`，避免切换归档清掉刚采集的证据）→ `collect_evidence(checks=[...])` → `save_handoff(phase="ready_for_review")` → `get_handoff(role="auto")` → `submit_review(verdict=..., task_id=..., review_version=..., review_request_id=...)`。证据状态包含 `valid` / `missing` / `stale` / `timeout` / `failed` / `unstable` / `unavailable` / `tampered` / `corrupted`，**仅 `valid` 允许审批通过**。能力边界：盲审隔离当前通过 **MCP 返回视图过滤** 与元数据摘要校验实现，不替代操作系统级文件系统隔离。

---

## 支持的工具与产物路径

`sync.py` 生成最小无冗余的确定性产物（字节级幂等 + SHA-256 漂移检测，绝不粗暴覆盖手改内容）：

- **根级 `AGENTS.md`**（≤ 150 行）：通用开放标准入口，原生支持 **Codex / Antigravity / Workbuddy / Pi / Grok CLI / Hermes / MiniMax Code / Kimi Code**。
- **根级 `CLAUDE.md` + `.claude/rules/`**：**Claude Code** 入口与规则目录（同时兼容 Grok CLI / Pi / Hermes / MiniMax Code）。
- **`.agents/rules/`**：**Antigravity** 规则目录（随项目入库共享）。
- **`.codebuddy/rules/`**：**Workbuddy** 规则目录（随项目入库共享）。
- **DeepSeek harness**：直接走 MCP 网关（`get_rules` / `get_handoff`），不生成额外项目文件。

---

## 快速开始（3 分钟）

### 前置条件（只需一次）

装好 **Git** 和 **[uv](https://docs.astral.sh/uv/)**：
- **Git**：Windows 用 `winget install Git.Git`；macOS 用 `xcode-select --install`；Linux 用 `sudo apt install git`。
- **uv**：
  - Windows PowerShell：`powershell -ExecutionPolicy ByPass -c "irm https://astral.sh/uv/install.ps1 | iex"`
  - macOS / Linux：`curl -LsSf https://astral.sh/uv/install.sh | sh`
  - 装完后**重开终端**，确认 `git --version` 和 `uv --version` 均可输出版本号。

### 1. 克隆并一键初始化

```bash
git clone https://github.com/TheSkyLife/agent-kit.git
cd agent-kit
uv sync
uv run python scripts/doctor.py --init
```

`--init` 会自动完成：
1. 从 `local/.env.example` 生成本机私有的 `local/.env`（已被 `.gitignore` 隔离）。
2. 安装三个 Git 钩子（`pre-commit` / `post-commit` / `post-merge`），macOS/Linux 自动赋予 `chmod 755`。
3. 打印**适配本机路径的 MCP 配置片段**（自动探测 `uv` 绝对路径，避免 macOS GUI 应用报 `ENOENT`）。
4. 执行一次完整环境自检。

### 2. 挂载到你的 AI 工具

把 `--init` 打印出的 JSON 粘贴到对应工具的 MCP 配置中；Claude Code 可直接一条命令全局挂载：

```bash
claude mcp add --scope user agent-kit -- uv --directory <agent-kit路径> run mcp_server/server.py
```

### 3. 验证闭环

重启工具后，直接发一句：**“给当前项目接入我的框架”**（或“检查一下框架环境状态”）。

接入项目时，可随即选择交接状态同步模式：
- **`local`**（默认）：`.agent-state/` **不入库**，仅本机可见，适合单机私有开发。
- **`tracked`**：`.agent-state/` **随业务项目入库**，其他机器/Agent `clone/pull` 后即可直接 `get_handoff` 续接上一任务的交接。代价是 git 历史会增加交接噪音，并行修改可能产生合并冲突。
- **`external`**：状态存外部 Git 仓库（Phase 2），需先配置 `local/targets.override.yaml` 的 `external_state_dir`。

例如：“给当前项目接入我的框架，交接状态随项目入库共享。”（对应 `state_sync="tracked"`）

---

## 仓库结构

```text
agent-kit/
├── mcp_server/     # FastMCP 意图网关（server.py）与跨平台路径桥接（path_bridge.py）
├── core/           # 通用核心协议（隐式交接 / 工作流 / 整洁代码 / 多端分工）
├── packs/          # 技术栈规则包（python-backend / data-analysis / web-frontend，含 golden/ 样本）
├── skills/         # 自包含可执行技能（Skill-as-Code）
├── adapters/       # 多端编译适配配置（targets.yaml）
├── hooks/          # Git 自动化钩子（pre-commit / post-commit / post-merge）
├── scripts/        # 确定性底层引擎（sync.py / doctor.py / index_gen.py）
├── local/          # 本机私有配置与凭证（local/.gitignore 物理隔离，不入库）
├── tests/          # 跨平台单元测试套件（100+ 用例）
└── INDEX.md        # 自动维护的轻量语义路由索引
```

---

## 欢迎参与共建

非常适合社区一起扩展的方向：
- **新增技术栈规则包**：在 `packs/<stack>/` 下新增 `rules.md` + `golden/` 样本（如 Go / Rust / Java / Flutter）
- **新增工具适配**：在 `adapters/targets.yaml` 追加几行配置即可支持 Cursor / Windsurf / Cline 等
- **新增确定性技能**：在 `skills/<name>/` 贡献跨平台 Python 小工具

详见 [CONTRIBUTING.md](CONTRIBUTING.md)。

## 开源协议

本项目采用 [GNU General Public License v3.0 (GPL-3.0)](LICENSE) 协议开源。
