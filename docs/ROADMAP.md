# agent-kit 产品演进路线图（未来努力方向）

> 本文档记录 `agent-kit` 从“跨工具规则同步脚手架”向“高价值 AI 研发基础设施”演进的中长期方向。

## 演进总览

```text
规则同步脚手架（当前）
  └─> 自动状态采集 + 确定性规则校验（拉开差距，建立护城河）
        └─> 可度量的团队 AI 研发知识库与治理平台（高价值天花板）
```

---

## 一、从“Prompt 软约束”升级为“系统级硬闭环”

当前 `core/implicit-protocol.md` 依赖模型自觉调用 `get_handoff` / `save_handoff`，在长对话或弱模型下存在遗漏风险。

- **客观现场自动采集**：在 `save_handoff` 或 Git hook 触发时，自动抓取 `git diff --stat`、最近一次测试/构建的失败摘要、当前未解决的分支状态等确定性事实写入 `.agent-state/`，模型的文字总结仅作补充。
- **接入宿主生命周期 Hook**：利用 Claude Code Hooks / IDE 事件钩子，在会话启动、上下文压缩前自动触发状态读取与落盘，将交接从“靠模型记性”变为“靠系统保障”。

## 二、从“静态文字规则”升级为“可执行、可验证的规则包”

同步脚本容易被复刻，但能真正拦截线上 Bug 的“规则 + 样本 + 校验器”资产具有高壁垒。

- **Rule + Golden + Guardrail 三位一体**：为 `packs/` 中的核心规则绑定确定性校验（如 `ruff` / `eslint` 规则片段、AST 检查脚本、或集成进 `doctor_check` / `pre-commit` 的一键校验），确保 Agent 不仅“读过规则”，且产出结果能被机器验证。
- **做厚高价值垂直场景**：在现有 `python-backend`、`data-analysis`、`web-frontend` 基础上，优先沉淀高踩坑场景（如数据库零停机迁移、异步并发陷阱、认证鉴权安全红线、跨平台构建等）。
- **包管理式按需订阅**：支持以版本化包的形式按需安装、升级外部或团队内部 `packs/`。

## 三、增加“可观测性与效果度量”

将“省 Token、少踩坑”从主观体感变成可量化指标。

- **规则有效性追踪**：统计 `get_rules` 各主题的命中频次，关联 `record_lesson` 写入后的同类报错复发率，定期识别并清理僵尸规则或低效规则。
- **Token 预算守护**：在 `sync.py` 中除行数限制外，增加常驻入口的 Token 计数与膨胀预警，辅助识别应下沉为按需拉取的规则内容。

## 四、从“个人跨工具”跨向“团队治理与资产分发”

- **基线与个人偏好分层**：明确区分“团队强制基线（CI 强校验、不可覆盖）”与“个人习惯（`local/preferences.md`）”。
- **增强团队安全脱敏与合并**：在 `record_lesson` 与 `external` 状态同步中，支持自定义敏感词/业务表名/内部域名脱敏规则，以及多人并行修改 `.agent-state/` 时的结构化合并策略。
- **新人一键继承团队记忆**：新成员克隆项目后，通过单条初始化命令继承团队历史踩坑库与环境体检基线。

## 五、顺应标准做减法，并审视开源协议

- **适配层收敛**：顺应业界向 `AGENTS.md` 与统一 Skill 规范收敛的趋势，减少 `adapters/targets.yaml` 对各家私有目录的冗余适配，将维护精力聚焦在 MCP 意图网关与规则包分发。
- **开源协议评估**：评估将 `pyproject.toml` 中的 `GPL-3.0-only` 调整为 `MIT` 或 `Apache-2.0` 的可行性，以降低企业团队与商业工具链集成时的法务阻力。

## 六、提升用户易用性与零门槛体验

降低首次安装、跨机配置与日常排错的心智负担，让“3 分钟配置”压缩到“30 秒开箱即用”：

- **MCP 自动探测与安全写入**：`doctor.py --init` 自动扫描本机已安装的 AI 客户端配置（如 Antigravity、Claude Code、Codex 等），在 `.bak` 备份后安全合并写入 `agent-kit` 节点，替代手动复制粘贴 JSON；同时探索基于 `uvx` 的免克隆启动方式。
- **`doctor.py --fix` 一键自愈**：对 hook 权限、LF 换行符、`core.autocrlf`、`.gitignore` 漏配等高频问题提供自动修复能力；无法自动修复的（如 SSH 未授权）直接输出可执行命令。
- **多机同步交互式向导**：提供 `doctor.py --setup-sync` 向导，用户只需输入私有 Git 仓库地址即可自动完成 `external` 目录克隆、`local/targets.override.yaml` 生成与连通性验证。
- **人类可读的全局状态面板**：提供轻量 `status` 视图，一眼查看已纳管项目数、生效的 `packs/`、最近交接时间与待处理的 `.conflict` 漂移文件，消除黑盒感。
- **冷启动偏好预设与批量接入**：在初始化时提供 2–3 套常见 `local/preferences.md` 模板一键选用，并支持扫描工作区目录批量接入已有 Git 项目。

## 七、竞品生态对比与借鉴方向

### 同类项目参考

| 类别 | 代表项目 | 核心能力 | 相对 `agent-kit` 的差异 |
| :--- | :--- | :--- | :--- |
| 多端规则同步 | `rulesync` (`dyoshikawa/rulesync`) | 从 `.rulesync/` 向 20+ 工具生成、同步规则，支持 `import` 反向导入 | 专注规则同步，不管会话交接与经验沉淀 |
| 多端规则同步 | `ai-rulez` (`Goldziher/ai-rulez`) | 单二进制 + `pre-commit` 分发 `.ai-rulez/` 规则，防配置漂移 | 无 MCP 网关与状态交接闭环 |
| 多端规则同步 | `syncai` / `agents-md-sync` | 基于配置或 CI 校验保持 `AGENTS.md` / `CLAUDE.md` 等文件一致 | 偏向纯静态文件对齐 |
| 跨工具交接记忆 | `ai-memory` (`akitaonrails`) | 面向多厂商 Agent 的会话交接协议（目标、失败测试、未竟事项） | 不负责多端规则同步与技术栈包管理 |
| 跨工具共享记忆 | `shared-agent-memory` / `agentmemory` / `mcp-memory-service` | 基于 MCP + 知识图谱/混合检索 + 原生 Hook 自动采集持久记忆 | 偏重“检索式记忆”，缺少确定性规则包与工程校验 |

### 生态位与可借鉴点

- **差异化定位**：`agent-kit` 罕见地以极简依赖（`mcp` + `pyyaml`）同时覆盖“规则分发 + 确定性交接（`.agent-state/`）+ 经验闭环（`record_lesson`）+ 跨平台桥接（`run_on_linux`）”。
- **向 `rulesync` 借鉴 `import` 能力**：支持老项目接入时自动扫描并反向导入已有的 `CLAUDE.md` / `.cursor/rules` / `AGENTS.md`，降低迁移成本。
- **向 `agentmemory` 借鉴原生 Hook 采集**：结合宿主客户端生命周期 Hook 自动收集变更与报错，减少对模型自觉调用 `save_handoff` 的依赖。
- **聚焦“Rule + Guardrail”空白区**：现有竞品大多停留在“同步文字”或“存储检索记忆”，将规则做成可机器校验、可度量复发率的工程闭环是建立长期护城河的关键。

## 八、多 Agent 盲审与角色视角隔离机制

解决“实施者与审查者共享全量交接导致确认偏误（偷看自评）”以及“多 Agent 接力/并发时的状态冲突与死循环”问题：

- **显式阶段状态机**：在 `.agent-state/` 引入轻量阶段元数据（`phase`: `planning` → `implementing` → `ready_for_review` → `fixing` → `done`，附 `last_author` 与 `review_round`）。`get_handoff(role="auto")` 默认依据 `phase` 自动切换视图，避免靠模型猜测角色。
- **信息四层隔离**：
  1. **公共契约层（`SPEC` + `DECISIONS`）**：验收标准与已确认的客观约束/技术妥协，全员可见，避免已知妥协被误报。
  2. **实施工作层（`HANDOFF`）**：仅 `implementer` / `fixer` 可见，对 `reviewer` **物理屏蔽**；写入方式改为按 `[author]` / 任务分段追加，防止多 Agent 接力时互相覆写抹掉进度。
  3. **机器客观证据层（`EVIDENCE`）**：由确定性脚本自动采集 `git diff --stat`、真实 `pytest`/`ruff` 退出码与精简日志，全员只读可见且 AI 不可篡改，防止“虚假测试通过”与只读审查盲区。
  4. **独立审计层（`REVIEW`）**：审查者专用输出，与实施进度分离，形成“规划 → 实施 → 盲审 → 定向修复”闭环。
- **问题分级与轮次熔断**：`REVIEW` 强制区分 `Blocker`（违反 `SPEC` / 明确 Bug / 规范红线，必须修并打回 `fixing`）与 `Suggestion`（风格或抽象偏好，不阻断验收）；设置最大盲审轮次（如超过 2 轮仍有分歧则标记 `needs_human`），由人类裁决，杜绝多 Agent 审改死循环。
