# agent-kit

个人团队跨平台 Agent 开发框架。核心思路：**不教 Agent 记文件名，只教它记交接与规则**。

## 一句话

规则集中托管，跨工具（Claude Code / Codex / Antigravity / DeepSeek Harness / Workbuddy / Pi / Grok CLI / Hermes / MiniMax Code 等）静默同步；开发上下文靠 `.agent-state/` 隐式交接，不靠记忆。

## 组成

- `mcp_server/`：MCP 工具（init_project / get_handoff / save_handoff / get_rules / run_on_linux / record_lesson / doctor_check）
- `core/`：通用规则（隐式协议 / 工作流 / 整洁代码 / 路由）
- `packs/`：技术栈规则包（python-backend / data-analysis / web-frontend，含 golden/ 黄金样本）
- `adapters/`：四端适配配置（targets.yaml）
- `hooks/`：git post-commit / post-merge 静默同步 + pre-commit 防泄漏与索引刷新
- `scripts/`：sync.py / doctor.py / index_gen.py
- `local/`：本地与机密（物理隔离，不入库）

## 快速开始

见《agent-kit 使用说明书》。最短路径：

```bash
uv sync
uv run python scripts/doctor.py --init
```

初始化会：生成 local/.env、安装三个 git 钩子（pre-commit / post-commit / post-merge）、输出本机 MCP 挂载片段并自检环境。

> **macOS 提示**：macOS 桌面/GUI 应用不继承 shell PATH，`--init` 会检测 `uv` 并优先输出其绝对路径（回退 `"uv"`）；钩子自动 `chmod 755` 可执行，并在开头补齐 Homebrew 与用户本地产物 PATH。

## 产物路径

- 根级 `AGENTS.md`：通用开放标准常驻入口（≤150 行，原生支持 Codex / Antigravity / Workbuddy / Pi / Grok CLI / Hermes / MiniMax Code / Kimi Code）
- 根级 `CLAUDE.md` + `.claude/rules/`：Claude Code 入口与规则目录（同时兼容 Grok CLI / Pi 等，随项目入库共享）
- `.agents/rules/`：Antigravity 规则目录（随项目入库共享）
- `.codebuddy/rules/`：Workbuddy 规则目录（随项目入库共享）
- DeepSeek harness：走 MCP 网关（get_rules / get_handoff），不生成项目级文件

## 规则语言

中文为主，代码与命令为英文。
