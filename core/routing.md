# 意图路由（routing）

## 作用

把用户自然语言意图映射到 agent-kit 的规则 / 工具 / 技术栈包。

## 路由规则

### 1. 规则路由（get_rules）
按关键词命中 INDEX.md 的索引项：

- 涉及交接、上下文、状态 → core/implicit-protocol.md
- 涉及流程、步骤、提交约定 → core/workflow.md
- 涉及命名、函数、注释、错误处理 → core/clean-code.md
- 涉及 Python 后端 → packs/python-backend.md
- 涉及数据 / 分析 / SQL → packs/data-analysis.md
- 涉及前端 / Web / 组件 → packs/web-frontend.md

未命中时：返回 INDEX.md 让 Agent 自行选择。

### 2. 工具路由
见 core/implicit-protocol.md 的意图路由表。

### 3. 技术栈路由（init_project）
- 探测到 pyproject.toml → python（附带 data-analysis 可选）
- 探测到 package.json → web-frontend
- 未探测到 → 询问目标技术栈

## 扩展

新增规则包时，同步更新 INDEX.md 的关键词索引，保持路由可达。
