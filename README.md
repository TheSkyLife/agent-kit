# agent-kit

个人团队跨平台 Agent 开发框架。核心思路：**不教 Agent 记文件名，只教它记交接与规则**。

## 一句话

规则集中托管，跨工具（DeepSeek Harness / Codex / Antigravity / Workbuddy）静默同步；开发上下文靠 `.agent-state/` 隐式交接，不靠记忆。

## 组成

- `mcp_server/`：MCP 工具（init_project / get_handoff / save_handoff / get_rules）
- `core/`：通用规则（隐式协议 / 工作流 / 整洁代码 / 路由）
- `packs/`：技术栈规则包（python-backend / data-analysis / web-frontend）
- `adapters/`：四端适配配置与模板
- `hooks/`：git post-commit 静默同步 + pre-commit 防泄漏
- `scripts/`：sync.py / doctor.py / index_gen.py
- `local/`：本地与机密（物理隔离，不入库）

## 快速开始

见《agent-kit 使用说明书》。最短路径：

```bash
uv sync
uv run python scripts/doctor.py --install-hooks
```

## 规则语言

中文为主，代码与命令为英文。
