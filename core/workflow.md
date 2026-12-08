# 标准工作流（workflow）

## 一、总流程

规划 → 实现 → 验证 → 交接 → 提交。

## 二、各阶段要点

### 规划
- 冷启动先 get_handoff，确认是否有未竟事项。
- 拆解任务为可验证的小步，每步有明确产出。

### 实现
- 先读 get_rules(topic) 对应规则再动手。
- 小步提交，每步保持可运行。

### 验证
- 改动必须能通过现有测试；新增逻辑补测试。
- 跑通 doctor.py --check 与项目自身测试。

### 交接
- 有未竟事项、关键决策、坑，写 save_handoff。
- 交接写「状态 + 下一步 + 理由」，不写流水账。

### 提交
- commit message 遵循约定（见下）。
- post-commit 自动静默同步，无需手动触发。

## 三、提交信息约定

格式：`类型(范围): 摘要`

类型：feat / fix / docs / refactor / test / chore

示例：
- feat(sync): 支持 Antigravity sync_dir 模式
- fix(doctor): 修复 Windows 钩子安装路径
- docs(core): 补充隐式交接示例

## 四、跨工具切换

切换工具（如 DeepSeek Harness → Codex）时：
1. 收尾 save_handoff 写清进度。
2. 新工具冷启动 get_handoff 承接。
3. 不依赖上一工具的记忆，只依赖交接文件。
