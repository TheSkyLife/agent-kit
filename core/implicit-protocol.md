# 隐式交接协议（implicit protocol）

> agent-kit 全局入口。所有接入本框架的 Agent 必须遵守本文件。
> 目标：不靠记忆文件名，只靠交接与规则。

## 一、核心原则

1. **先查交接，再动手**：每次会话冷启动，先 `get_handoff` 读取 `.agent-state/`。
2. **先读规则，再写代码**：动手前用 `get_rules` 拉取相关规则（技术栈 / 工作流）。
3. **收尾必留交接**：改动有未竟事项，收尾 `save_handoff`，绝不只留代码不留说明。
4. **规则中文，代码英文**：文档与规则用中文，代码标识符、命令用英文。

## 二、生命周期

| 阶段 | 动作 | 工具 |
|------|------|------|
| 冷启动 | 读项目交接与状态 | get_handoff(project_path) |
| 规划 | 拉取相关规则 | get_rules(topic) |
| 开发 | 遵守 core + packs 规则 | — |
| 收尾 | 写回交接与决策 | save_handoff(project_path, ...) |
| 提交 | 自动静默同步 | git post-commit hook |

## 三、意图路由（MCP 工具选型）

| 用户意图 | 工具 | 说明 |
|----------|------|------|
| "接入我的框架" / 初始化 | init_project(project_path) | 识别技术栈生成多端配置 |
| "接着做" / 了解进度 | get_handoff(project_path, role="auto") | 按阶段状态机做 MCP 视图隔离（盲审时过滤 HANDOFF） |
| "记一下" / 交接 / 提审 | save_handoff(project_path, ..., phase) | 带锁原子写交接；切入 ready_for_review 采 Git 现场并核验证据 |
| "提交盲审结论" | submit_review(project_path, verdict, review_version, task_id, review_request_id, blockers, suggestions) | 仅限 ready_for_review 提交；须携带 get_handoff 返回的 task_id / review_version / review_request_id；approve 须证据 valid；超轮次触发 needs_human |
| "采集客观证据" | collect_evidence(project_path, checks) | 显式执行校验命令，前后采指纹写 EVIDENCE（missing/stale/timeout/failed/unstable/unavailable/tampered/corrupted 均不可通过） |
| 询问规则 / 规范 | get_rules(topic) | 按关键词路由 |
| "去 WSL / Linux 跑测试" | run_on_linux(command, target) | 路径自动映射 + 高危拦截 + 日志精简 |
| "把这个坑记下来" | record_lesson(summary, scope) | 脱敏后沉淀规则 + 自动提交 |
| "检查框架状态" | doctor_check() | 一键环境体检 |

## 四、核心红线

1. 不提交密钥、token、内网 IP 到仓库（local/ 隔离，pre-commit 双扫描）。
2. 不粗暴覆盖他人已生成的同步产物（漂移冲突留 `.conflict` 提示）。
3. 跨平台文件一律 UTF-8 无 BOM + LF 行尾。
4. 规则改动只改 agent-kit 源（core/、packs/），产物由同步自动生成。

## 五、触发优先级

冷启动读交接 > 拉规则 > 开发 > 收尾写交接 > 提交同步。
任何一步与红线冲突时，红线优先。
