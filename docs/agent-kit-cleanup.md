# agent-kit 本地工作区清理规程

> 沉淀自 P1-A / P1-B 并行工作树的合并与清理（2026-12-15）。本文档适用于 `agent-kit` 本地仓库的常规收尾。

## 一、适用场景

在主仓（即 `agent-kit` 仓库根目录）上，多个 `git worktree` 并行开发完成并合并进 `main` 之后，需要：

- 删除已完成并合并的独立 worktree（如 `agent-kit-p1a`、`agent-kit-p1b`）
- 删除对应的本地特性分支（如 `feat/doctor-ux`、`feat/sync-budget-hooks`）
- 清理 `.agent-state/`、`.memsearch/` 等未跟踪的本地交接状态残留
- 让工作区回归“只有 `main` + 工作区干净”的终态

## 二、核心原则

| 原则 | 说明 |
|------|------|
| **先合并，再删除** | 分支必须已合并进 `main`（`git branch --merged main` 包含它）后，才允许 `git branch -d` 删除。未合并的分支用 `-d` 会被拒绝，属正常保护，不要绕开用 `-D`，除非确认独有提交已被放弃且已备份。 |
| **在主仓目录执行** | `git worktree remove / prune` 必须在主仓根目录下执行，不能在父目录或 worktree 子目录里执行，否则报 `not a git repository`。 |
| **未跟踪目录用 `--force`** | worktree 下若有未跟踪的 `.agent-state/`、`.memsearch/`，`git worktree remove` 默认会拒绝，需加 `--force`，这会连同这些残留目录一并删除，无需单独 `Remove-Item`。 |
| **状态目录不入仓** | `.agent-state/`、`.memsearch/` 已加入 `.gitignore`，后续不再出现在 `git status`，也不需要手工删；想彻底清掉时直接 `Remove-Item -Recurse .agent-state, .memsearch` 即可。 |

## 三、标准收尾步骤（每次任务完事后）

在主仓根目录下依次执行（下面的 `<repo>` 请替换为当前主仓根路径，如 `agent-kit`）：

```powershell
# 0. 回到主仓并确认分支已合并
cd <repo>
git pull
git branch --merged main   # 应能看到已合并的特性分支名称

# 1. （如已推过远端）推送 main
git push origin main

# 2. 删除独立工作树（必须在主仓目录下执行；有未跟踪目录需加 --force）
git worktree remove --force ../agent-kit-p1a
git worktree remove --force ../agent-kit-p1b
# 若还有其他遗留 worktree，同理处理

# 3. 清理 worktree 元数据空壳
git worktree prune

# 4. 删除已合并的本地特性分支
git branch -d feat/doctor-ux
git branch -d feat/sync-budget-hooks

# 5. 删除远端同名分支（仅当初有 git push 推送过时才需要；没推过会报错，可忽略）
git push origin --delete feat/doctor-ux   # 可选
git push origin --delete feat/sync-budget-hooks   # 可选

# 6. 验收
git worktree list     # 应只剩 <main-repo> [main]
git branch -vv        # 应只剩 main（以及 origin/main 远程跟踪）
git status --short    # 应为空
```

预期验收输出示例：

```text
<main-repo>  <short-sha> [main]
* main <sha> [origin/main] chore: ignore local agent state dirs (.agent-state/.memsearch)
  remotes/origin/HEAD -> origin/main
  remotes/origin/main c9d5abe ...
## main...origin/main
```

（`git status --short` 无输出，即干净。）

## 四、.gitignore（已生效）

主仓 `.gitignore` 尾部已追加：

```text
# agent-kit 本地交接状态（每次任务新建、不用手工删）
.agent-state/
.memsearch/
```

此为提交 `c9d5abe chore: ignore local agent state dirs (.agent-state/.memsearch)` 的内容，已推送 `origin/main`。

## 五、特殊情况处理

| 现象 | 原因 | 处理 |
|------|------|------|
| `fatal: not a git repository` | 在非仓库根目录（如父目录）下执行了 `git worktree` | 改在 `cd <repo>` 后执行 |
| `validation failed, cannot remove working tree: '.git' does not exist` | worktree 目录被手工删了一半，`.git` 文件消失但 git 登记还在 | 先 `git worktree prune`，再把剩余空壳目录 `rmdir / Remove-Item` 掉 |
| `git branch -d` 报 `not fully merged` | 分支有未合并的提交 | 确认无独有内容后 `git branch -D`；或先把提交合并/cherry-pick 进 main |
| 远端已删、本地还有 `origin/xxx` 残影 | `git fetch --prune` 未执行 | `git fetch --prune` 清理远程跟踪分支 |

## 六、开新任务的完整闭环（参考）

```powershell
cd <repo>
git pull
git worktree add ../agent-kit-p2c -b feat/xxx
# 在 p2c 内开发、save_handoff、提交、合并...

cd <repo>
git merge --no-ff feat/xxx
git push origin main
git worktree remove --force ../agent-kit-p2c
git worktree prune
git branch -d feat/xxx
git worktree list        # 只剩主仓
git status --short       # 干净
```

## 七、红线（不要做）

1. 不要在仓库父目录直接执行 `git worktree remove / prune`。
2. 不要对未合并分支直接用 `git branch -D` 强制删除，除非确认独有提交已被放弃。
3. 不要手动删除或编辑 `.agent-state/STATE.json`；交接状态的变更走 `save_handoff` / `submit_review` / `collect_evidence`。
4. 不要把 `.agent-state/` 或 `.memsearch/` 加进 git 提交（已被 `.gitignore` 覆盖）。

---

### 关联文档

- `core/workflow.md` — 标准工作流（提交、分支策略）
- `core/implicit-protocol.md` — 隐式交接协议（状态采集与 `.agent-state/` 使用）
