# agent-kit 规则索引

`get_rules` 按关键词在此索引中路由，再按需拉取正文。索引保持轻量。

## core（通用规则，所有技术栈适用）

| 关键词 | 文件 | 说明 |
|--------|------|------|
| 整洁 / clean / 代码风格 / 规范 / 命名 / 函数 / 注释 / 错误处理 | core/clean-code.md | 整洁代码规范（clean-code） |
| 交接 / handoff / 上下文 / 状态 / 冷启动 / 收尾 | core/implicit-protocol.md | 隐式交接协议（implicit protocol） |
| 路由 / routing / 分派 / 意图 / 工具分工 / 选型 | core/routing.md | 多端工具分工（routing） |
| 工作流 / 流程 / workflow / 规划 / 提交 / commit | core/workflow.md | 标准工作流（workflow） |

## packs（技术栈规则包）

| 关键词 | 文件 | 说明 |
|--------|------|------|
| 数据 / 分析 / pandas / sql / 报表 / 指标 / numpy | packs/data-analysis/rules.md | 数据分析规则包（data-analysis） |
| ppt / 课件 / 宣讲 / 演讲 / 汇报 / 逐字稿 / 纲要 / slides / python-pptx | packs/ppt-keynote/rules.md | PPT 与宣讲课件制作规则包（ppt-keynote） |
| python / 后端 / backend / pytest / 接口 / fastapi / pydantic / ruff / async | packs/python-backend/rules.md | Python 后端规则包（python-backend） |
| 前端 / web / react / vue / typescript / 组件 / ts / next / css | packs/web-frontend/rules.md | Web 前端规则包（web-frontend） |
