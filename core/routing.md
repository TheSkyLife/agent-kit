# 四端工具分工（routing）

## 作用

说明 Codex / Antigravity / DeepSeek harness / Workbuddy 四款工具的长板与推荐分工，
让多 Agent 接力开发时“对号入座”，减少工具间重复与冲突。

## 工具分工

| 工具 | 长板 | 推荐场景 |
|------|------|----------|
| DeepSeek harness | 规划、需求拆解、方案设计 | 需求澄清、架构设计、验收标准制定 |
| Codex | 编码、单测、命令执行 | 写代码、跑测试、修 Bug |
| Antigravity | 前端 / 界面联调 | 前端开发、视觉联调、浏览器交互 |
| Workbuddy | 项目级规则协作、代码审查 | 按团队规则自检、Code Review |

## 使用原则

1. 需求先行：先让 DeepSeek harness 规划并 `save_handoff`，再切 Codex 编码。
2. 规则共享：四端统一通过 agent-kit（AGENTS.md / rules 目录 / MCP）共享同一套规则。
3. 上下文接力：切换工具前 `save_handoff`，切换后 `get_handoff`，不提文件名。

## 规则按需加载

具体规则正文通过 `get_rules(topic)` 按需拉取（workflow / clean-code / packs），不常驻上下文。
