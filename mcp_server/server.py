"""agent-kit MCP 服务：init_project / get_handoff / save_handoff / submit_review / collect_evidence / get_rules / run_on_linux / record_lesson / doctor_check。"""
from __future__ import annotations

import contextlib
import io
import re
import shutil
import subprocess
import sys
import threading
from datetime import datetime
from pathlib import Path

from mcp.server.mcpserver import MCPServer

AGENT_KIT = Path(__file__).resolve().parents[1]
SCRIPTS = AGENT_KIT / "scripts"
MCP_SERVER = Path(__file__).resolve().parent
for _p in (SCRIPTS, MCP_SERVER):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

import sync as sync_mod  # noqa: E402
import doctor as doctor_mod  # noqa: E402
import index_gen  # noqa: E402
import path_bridge  # noqa: E402
import state_store  # noqa: E402
import evidence as evidence_mod  # noqa: E402

mcp = MCPServer("agent-kit")

_EXTERNAL_GIT_LOCK = threading.Lock()


def _external_state_root() -> Path | None:
    """external 模式下外部状态 Git 仓库根目录；非 external 或未配置 external_state_dir 返回 None。"""
    config = sync_mod.load_config()
    if config.get("state_sync") == "external" and config.get("external_state_dir"):
        return Path(config["external_state_dir"]).expanduser().resolve()
    return None


def _state_dir(project: Path) -> Path:
    """交接状态目录：local/tracked 存项目内 .agent-state/；external 存配置的外部目录（按 project_id 分桶）。"""
    root = _external_state_root()
    if root is not None:
        return root / sync_mod._project_id(project) / ".agent-state"
    return project / ".agent-state"


def _pull_external_state(root: Path) -> None:
    """external 状态仓库 git pull --ff-only（短超时，失败静默；无 .git 则跳过）。"""
    if not (root / ".git").exists():
        return
    with _EXTERNAL_GIT_LOCK:
        try:
            subprocess.run(
                ["git", "-C", str(root), "pull", "--ff-only"],
                capture_output=True, encoding="utf-8", errors="replace", timeout=15, check=False,
            )
        except (subprocess.TimeoutExpired, OSError):
            pass


def _push_external_state(root: Path, project_id: str) -> None:
    """external 状态仓库后台 git add + commit + push（后台线程执行，不阻塞 MCP 响应）。"""
    if not (root / ".git").exists():
        return
    rel = f"{project_id}/.agent-state"

    def _run() -> None:
        with _EXTERNAL_GIT_LOCK:
            try:
                subprocess.run(
                    ["git", "-C", str(root), "add", rel],
                    capture_output=True, encoding="utf-8", errors="replace", timeout=30, check=False,
                )
                subprocess.run(
                    ["git", "-C", str(root), "commit", "--only", "-m", "chore(state): 更新隐式交接", "--", rel],
                    capture_output=True, encoding="utf-8", errors="replace", timeout=30, check=False,
                )
                subprocess.run(
                    ["git", "-C", str(root), "push"],
                    capture_output=True, encoding="utf-8", errors="replace", timeout=30, check=False,
                )
            except (subprocess.TimeoutExpired, OSError):
                pass

    threading.Thread(target=_run, daemon=True).start()


@mcp.tool()
def init_project(
    project_path: str,
    create_if_missing: bool = False,
    state_sync: str = "local",
) -> str:
    """把空白业务项目接入 agent-kit：识别技术栈，生成多端配置与隐式交接目录（目标目录默认须已存在）。

    state_sync 决定隐式交接状态（.agent-state/）是否随业务项目入库：
      - local：单机私有，不入库，默认。多机/多 Agent 无法直接读取彼此交接。
      - tracked：随业务项目入库共享，clone/pull 后即可续上交接。
      - external：状态存外部 Git 仓库（Phase 2 接口，需配置 external_state_dir）。
    """
    valid_modes = ("local", "tracked", "external")
    mode = (state_sync or "local").strip().lower()
    if mode not in valid_modes:
        return f"错误：未知 state_sync「{state_sync}”，可用：{', '.join(valid_modes)}"

    project = Path(project_path).expanduser().resolve()
    if not project.exists():
        if not create_if_missing:
            return f"错误：项目目录不存在 {project}（若确需新建请显式传 create_if_missing=True）"
        project.mkdir(parents=True, exist_ok=True)
    config = sync_mod.load_config()
    config["state_sync"] = mode
    result = sync_mod.sync_project(project, config)
    sync_mod.register_project(project)
    stacks = ", ".join(result["stacks"]) if result["stacks"] else "（未识别，需确认）"
    lines = [f"已接入 agent-kit：{project}", f"技术栈：{stacks}", f"状态同步模式：{mode}"]
    for r in result["results"]:
        lines.append(f"  [{r['status']}] {r['output']}")
    hint = {
        "local": "交接状态不入库，仅本机可见；多机/多 Agent 续接请改用 tracked 或 external。",
        "tracked": "交接状态随业务项目入库，clone/pull 后其他 Agent 可直接 get_handoff 续接。",
        "external": "状态存外部 Git 仓库（Phase 2），请先配置 local/targets.override.yaml 的 external_state_dir。",
    }[mode]
    lines.append(f"提示：{hint} 交接读 get_handoff，规则读 get_rules，收尾 save_handoff。")
    return "\n".join(lines)


@mcp.tool()
def get_handoff(project_path: str, role: str = "auto") -> str:
    """在同一状态锁内读取交接与审查快照，计算绑定 task_id/代码/SPEC/DECISIONS 的 review_version。"""
    project = Path(project_path).expanduser().resolve()
    root = _external_state_root()
    if root is not None:
        _pull_external_state(root)  # external 模式：读取前先拉取远端最新状态
    state = _state_dir(project)
    prefs = sync_mod.load_preferences()
    has_state = (state / "STATE.json").exists() or (state / "EVIDENCE.json").exists()
    if not has_state:
        try:
            return state_store.build_handoff_view(state, role=role, preferences=prefs)
        except ValueError as exc:
            return f"错误：{exc}"

    with state_store.state_lock(state):
        snap_before = evidence_mod.capture_git_snapshot(project)
        if not snap_before.get("ok"):
            return f"错误：代码现场采集失败（{snap_before.get('error', '')}），请重试 get_handoff。"
        live_ev_status, _ = evidence_mod.verify_evidence_freshness(
            project, state, write_missing_stub=False
        )
        st = state_store.load_state(state)
        cur_task = (st or {}).get("task_id", "")
        cur_req_id = (st or {}).get("review_request_id", "")
        review_version = state_store.compute_review_version(
            state, cur_task, snap_before.get("fingerprint", ""), review_request_id=cur_req_id
        )
        try:
            view = state_store.build_handoff_view(
                state,
                role=role,
                preferences=prefs,
                live_evidence_status=live_ev_status,
                review_version=review_version,
            )
        except ValueError as exc:
            return f"错误：{exc}"
        snap_after = evidence_mod.capture_git_snapshot(project)
        if not snap_after.get("ok") or snap_after.get("fingerprint") != snap_before.get("fingerprint"):
            return "错误：读取交接期间代码现场发生变化，快照不一致，请重试 get_handoff。"
        return view


@mcp.tool()
def save_handoff(
    project_path: str,
    handoff: str = "",
    decisions: str = "",
    spec: str = "",
    author: str = "",
    task_id: str = "",
    phase: str = "",
    reason: str = "",
    handoff_mode: str = "append",
    reset_rounds: bool = False,
) -> str:
    """写入项目隐式交接与阶段状态：handoff 默认带锁原子追加；禁止直接设 done（仅审查通过可进 done），人工结束用 closed_by_human+reason。"""
    phase_clean = phase.strip().lower()
    if phase_clean and phase_clean not in state_store.VALID_PHASES:
        return f"错误：未知 phase「{phase}」，可用：{', '.join(state_store.VALID_PHASES)}"
    if phase_clean == "done":
        return (
            "错误：普通交接不能直接设为 done，仅允许通过 submit_review(verdict='approve') 验收通过进入 done；"
            "若需人工强制结束，请使用 phase='closed_by_human' 并提供 reason。"
        )
    if phase_clean == "closed_by_human" and not reason.strip():
        return "错误：phase='closed_by_human' 必须提供 reason 说明人工结束原因。"
    mode_clean = (handoff_mode or "append").strip().lower()
    if mode_clean not in state_store.VALID_HANDOFF_MODES:
        return f"错误：未知 handoff_mode「{handoff_mode}」，可用：{', '.join(state_store.VALID_HANDOFF_MODES)}"

    project = Path(project_path).expanduser().resolve()
    state = _state_dir(project)
    state.mkdir(parents=True, exist_ok=True)
    written: list[str] = []
    evidence_note = ""

    with state_store.state_lock(state):
        existing_state = state_store.load_state(state)
        old_phase = (existing_state or {}).get("phase", "")
        old_task_id = (existing_state or {}).get("task_id", "")
        new_task_id = task_id.strip()
        switching_task = bool(new_task_id and old_task_id and new_task_id != old_task_id)

        # 熔断保护：needs_human 态下，普通阶段更新或切换 task_id 不能绕过熔断，必须显式 reset_rounds=True
        if old_phase == "needs_human" and not reset_rounds:
            if (phase_clean and phase_clean != "needs_human") or switching_task:
                return (
                    "错误：当前处于 needs_human 熔断态，普通阶段更新或切换任务不能解除熔断；"
                    "请由人类裁决后显式传 reset_rounds=True 解锁。"
                )

        effective_task_id = new_task_id or old_task_id

        # 切换到新 task_id 时自动归档旧 HANDOFF.md / REVIEW.md 并清理旧 EVIDENCE，避免污染新任务
        if switching_task:
            archived = state_store.archive_task_artifacts(state, old_task_id)
            if archived:
                written.append("归档(" + "/".join(p.name for p in archived) + ")")

        if handoff:
            written.append(
                state_store.write_handoff_section(
                    state, handoff, author=author, task_id=effective_task_id, mode=mode_clean
                )
            )
        if spec:
            state_store.atomic_write_text(state / "SPEC.md", spec)
            written.append("SPEC.md")
        if decisions:
            dfile = state / "DECISIONS.md"
            if dfile.exists():
                stamp = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
                sep = f"\n\n---\n<!-- 追加于 {stamp} -->\n\n"
                existing_d = dfile.read_text(encoding="utf-8")
                state_store.atomic_write_text(dfile, existing_d + sep + decisions.rstrip("\n") + "\n")
            else:
                state_store.atomic_write_text(dfile, decisions)
            written.append("DECISIONS.md（追加）")

        ev_status: str | None = None
        if phase_clean == "ready_for_review":
            ev_status, ev_detail = evidence_mod.verify_evidence_freshness(project, state)
            evidence_note = f"；证据核验[{ev_status}]：{ev_detail}"

        if phase_clean or author.strip() or new_task_id or reset_rounds or existing_state is not None:
            st = existing_state if existing_state is not None else state_store.default_state(task_id=new_task_id)
            if switching_task:
                st["task_id"] = new_task_id
                st["review_round"] = 0
                st["review_request_id"] = ""
                st["needs_human_reason"] = ""
                st["evidence_status"] = "missing"
                if not phase_clean:
                    st["phase"] = "planning"
            elif new_task_id:
                st["task_id"] = new_task_id
            if phase_clean:
                st["phase"] = phase_clean
                if phase_clean == "ready_for_review":
                    # 从其他阶段进入（或切换任务进入）ready_for_review 时生成新请求 ID；已在该阶段普通保存不更换
                    if old_phase != "ready_for_review" or switching_task or not st.get("review_request_id"):
                        st["review_request_id"] = state_store.new_review_request_id()
                if phase_clean != "needs_human":
                    st["needs_human_reason"] = ""
                if phase_clean == "closed_by_human":
                    st["closed_reason"] = reason.strip()
                else:
                    st.pop("closed_reason", None)
            if author.strip():
                st["last_author"] = author.strip()
            if reset_rounds:
                st["review_round"] = 0
                st["needs_human_reason"] = ""
            if ev_status is not None:
                st["evidence_status"] = ev_status
            state_store.save_state(state, st)
            written.append("STATE.json")

    if written:
        root = _external_state_root()
        if root is not None:
            _push_external_state(root, sync_mod._project_id(project))  # external 模式：后台提交并推送
    base = "已写入 " + (", ".join(written) if written else "（未提供内容，无写入）")
    return base + evidence_note


@mcp.tool()
def submit_review(
    project_path: str,
    verdict: str,
    review_version: str = "",
    task_id: str = "",
    review_request_id: str = "",
    blockers: list[str] | None = None,
    suggestions: list[str] | None = None,
    summary: str = "",
    reviewer: str = "reviewer",
) -> str:
    """提交盲审结论：必须携带 review_version 绑定实际审查版本，仅限 ready_for_review，approve 须证据 valid。"""
    v = (verdict or "").strip().lower()
    if v not in state_store.VALID_VERDICTS:
        return f"错误：未知 verdict「{verdict}」，可用：{', '.join(state_store.VALID_VERDICTS)}"

    clean_blockers = [b.strip() for b in (blockers or []) if b and b.strip()]
    clean_suggestions = [s.strip() for s in (suggestions or []) if s and s.strip()]
    if v == "approve" and clean_blockers:
        return "错误：存在 Blocker 时不能 approve，请改用 verdict='request_changes'。"
    if v == "request_changes" and not clean_blockers:
        return "错误：request_changes 必须至少列出一条 Blocker（仅有 Suggestion 不得阻断验收）。"

    project = Path(project_path).expanduser().resolve()
    state = _state_dir(project)
    with state_store.state_lock(state):
        st = state_store.load_state(state)
        if st is None:
            return "错误：项目尚未初始化阶段状态，仅允许在 ready_for_review 阶段提交盲审。"
        cur_phase = st.get("phase", "")
        if cur_phase == "needs_human":
            return "错误：当前处于 needs_human 熔断态，请由人类裁决并通过 save_handoff(..., reset_rounds=True) 解锁。"
        if cur_phase != "ready_for_review":
            return f"错误：当前阶段为 {cur_phase}，仅允许在 ready_for_review 阶段提交盲审。"

        tid = task_id.strip()
        if not tid:
            return "错误：submit_review 必须提供非空的 task_id（从 get_handoff 的 STATE 头部获取）。"
        if tid != st.get("task_id", ""):
            return (
                f"错误：任务 ID 不匹配（提交={tid}，当前={st.get('task_id', '')}），"
                "请重新读取交接后再提交审查。"
            )

        cur_req_id = st.get("review_request_id", "")
        if not cur_req_id:
            return "错误：当前无有效的提审请求 ID（可能已被消费），请重新提审后再提交审查。"
        if review_request_id.strip() and review_request_id.strip() != cur_req_id:
            return (
                f"错误：提审请求 ID 不匹配（提交={review_request_id.strip()}，当前={cur_req_id}），"
                "请重新读取交接后再提交审查。"
            )

        snap = evidence_mod.capture_git_snapshot(project)
        if not snap.get("ok"):
            return f"错误：Git 现场采集失败（{snap.get('error', '')}），无法提交盲审。"

        rv = review_version.strip()
        if not rv:
            return "错误：submit_review 必须提供非空的 review_version（从 get_handoff 的 STATE 头部获取）。"
        expected_rv = state_store.compute_review_version(
            state, tid, snap.get("fingerprint", ""), review_request_id=cur_req_id
        )
        if rv != expected_rv:
            return (
                f"错误：审查版本不匹配（提交={rv}，当前={expected_rv}），"
                "代码、契约或提审轮次已变更，请重新读取交接并审查。"
            )

        ev_status, ev_detail = evidence_mod.verify_evidence_freshness(
            project, state, write_missing_stub=False
        )
        st["evidence_status"] = ev_status
        if v == "approve" and ev_status != "valid":
            state_store.save_state(state, st)
            return (
                f"错误：当前证据状态为 {ev_status}（{ev_detail}），不能审批通过（approve）；"
                "请先在稳定代码版本上重新调用 collect_evidence。"
            )
        rnd = int(st.get("review_round", 0)) + 1
        max_rnd = int(st.get("max_review_rounds", state_store.DEFAULT_MAX_REVIEW_ROUNDS))
        st["review_round"] = rnd
        st["review_request_id"] = ""  # 消费本次提审请求 ID，防止重复/旧请求提交
        st["last_author"] = (reviewer or "reviewer").strip()

        if v == "approve":
            st["phase"] = "done"
            st["needs_human_reason"] = ""
        elif rnd >= max_rnd:
            st["phase"] = "needs_human"
            st["needs_human_reason"] = f"第 {rnd} 轮盲审仍有 {len(clean_blockers)} 项 Blocker，触发熔断，请人类裁决。"
        else:
            st["phase"] = "fixing"
            st["needs_human_reason"] = ""

        state_store.append_review_entry(
            state,
            round_num=rnd,
            verdict=v,
            blockers=clean_blockers,
            suggestions=clean_suggestions,
            summary=summary,
            reviewer=st["last_author"],
            task_id=st.get("task_id", ""),
            code_fingerprint=snap.get("fingerprint", ""),
            evidence_status=ev_status,
        )
        state_store.save_state(state, st)

    root = _external_state_root()
    if root is not None:
        _push_external_state(root, sync_mod._project_id(project))

    msg = f"已提交第 {rnd}/{max_rnd} 轮盲审（{v}），当前阶段：{st['phase']}"
    if st["phase"] == "needs_human":
        msg += f"（{st['needs_human_reason']}）"
    return msg


@mcp.tool()
def collect_evidence(
    project_path: str,
    checks: list[str] | None = None,
    cwd: str = "",
    timeout: int = 60,
) -> str:
    """显式执行项目校验命令，记录命令/目录/退出码/耗时及 Git 现场，写入只读 EVIDENCE.md 与 EVIDENCE.json。"""
    project = Path(project_path).expanduser().resolve()
    state = _state_dir(project)
    with state_store.state_lock(state):
        content = evidence_mod.collect_evidence(
            project,
            state,
            checks=checks,
            cwd=cwd,
            timeout=timeout,
            is_dangerous_fn=_is_dangerous,
            condense_fn=_condense_log,
        )
        st = state_store.load_state(state)
        if st is not None:
            ev_status, _ = evidence_mod.verify_evidence_freshness(project, state)
            st["evidence_status"] = ev_status
            state_store.save_state(state, st)
    root = _external_state_root()
    if root is not None:
        _push_external_state(root, sync_mod._project_id(project))
    return content


@mcp.tool()
def get_rules(topic: str, include_golden: bool = False) -> str:
    """按关键词拉取规则正文（core/ 或 packs/），未命中返回索引；命中 pack 附带 golden/ 样本（include_golden=True 时内联正文）。"""
    index = sync_mod.AGENT_KIT / "INDEX.md"
    if not index.exists():
        return "（INDEX.md 不存在）"
    mapping = sync_mod.parse_index(index)
    t = topic.strip().lower()
    if not t:
        return sync_mod.read_index_help(index)
    allow_reverse = len(t) >= 2  # 短关键词禁用反向 t in k，避免单字符/空串全量命中
    matched = []
    for keywords, path in mapping:
        if allow_reverse:
            hit = any(k.lower() in t or t in k.lower() for k in keywords)
        else:
            hit = any(k.lower() in t for k in keywords)
        if hit:
            matched.append(path)
    seen: set[str] = set()
    matched = [p for p in matched if not (p in seen or seen.add(p))]
    if not matched:
        return sync_mod.read_index_help(index)
    out = []
    for rel in matched:
        f = sync_mod.AGENT_KIT / rel
        if not f.exists():
            continue
        out.append(f"===== {rel} =====\n{f.read_text(encoding='utf-8')}")
        golden_dir = f.parent / "golden"
        if golden_dir.is_dir():
            samples = sorted((p for p in golden_dir.iterdir() if p.is_file()), key=lambda x: x.name)
            if samples:
                parent = rel.rsplit("/", 1)[0]
                if include_golden:
                    for s in samples:
                        out.append(f"===== {parent}/golden/{s.name} =====\n{s.read_text(encoding='utf-8')}")
                else:
                    paths = ", ".join(f"{parent}/golden/{s.name}" for s in samples)
                    out.append(f"（黄金样本：{paths}，可传 include_golden=True 内联正文）")
    return "\n\n".join(out)


# === Phase 2：跨端执行 + 经验沉淀 + 环境体检 ===

DANGEROUS_PATTERNS = [
    (re.compile(r"\brm\b[^\n]*\s-{1,2}[a-zA-Z]*r[a-zA-Z]*f[a-zA-Z]*\s+(?:/|\*|~)(?:\s|$)"), "递归强制删除根/家目录"),
    (re.compile(r"\brm\b[^\n]*\s-{1,2}[a-zA-Z]*f[a-zA-Z]*r[a-zA-Z]*\s+(?:/|\*|~)(?:\s|$)"), "递归强制删除根/家目录"),
    (re.compile(r"\b(mkfs(?:\.\w+)?|fdisk|parted)\b"), "磁盘格式化/分区"),
    (re.compile(r"\bdd\b[^\n]*\bof=/(?:dev|proc)"), "写块设备"),
    (re.compile(r":\(\)\s*\{\s*:\|:&\s*\};:"), "fork bomb"),
    (re.compile(r"\b(shutdown|reboot|halt|poweroff|init\s+[06])\b"), "关机/重启"),
]

ERROR_HINTS = ("error", "failed", "traceback", "exception", "assert", "fatal", "not found", "cannot")


def _is_dangerous(command: str) -> str | None:
    for pat, label in DANGEROUS_PATTERNS:
        if pat.search(command):
            return label
    return None


def _condense_log(raw: str, max_chars: int = 4000) -> str:
    """过滤冗余进度条/空行，仅保留关键错误行与尾部输出，防止撑爆上下文。"""
    text = raw.replace("\r\n", "\n").replace("\r", "\n")
    lines = [ln.rstrip() for ln in text.split("\n")]
    lines = [ln for ln in lines if ln.strip()]
    if not lines:
        return "（无输出）"
    key = [ln for ln in lines if any(h in ln.lower() for h in ERROR_HINTS)]
    picked: list[str] = []
    seen: set[str] = set()
    for ln in key + lines[-40:]:
        if ln not in seen:
            seen.add(ln)
            picked.append(ln)
    out = "\n".join(picked)
    if len(out) > max_chars:
        out = out[-max_chars:] + "\n…（日志已截断）"
    return out


def _map_command_for_wsl(command: str) -> str:
    """把命令中的 Windows 盘符路径映射为 WSL2 /mnt/... 路径。"""
    return re.sub(r"\b[A-Za-z]:[\\/][^\s\"']+", lambda m: path_bridge.to_wsl(m.group(0)), command)


@mcp.tool()
def run_on_linux(command: str, target: str = "wsl") -> str:
    """在 Linux 环境执行命令（WSL2 / 远端 SSH / 本机 POSIX），自动映射 Windows 路径，返回退出码与精简日志摘要。"""
    cmd = command.strip()
    if not cmd:
        return "错误：command 为空"
    danger = _is_dangerous(cmd)
    if danger:
        return f"错误：命令疑似高危操作（{danger}），已拒绝执行。"
    target_raw = (target or "wsl").strip()
    tgt = target_raw.lower()
    env = doctor_mod._load_env_vars()
    if tgt == "wsl":
        if shutil.which("wsl") is None:
            return "错误：未检测到 wsl（Windows 需启用 WSL2；macOS/Linux 请用 target='local' 或 'ssh:<别名>'）"
        distro = env.get("WSL_DISTRO")
        args = ["wsl"] + (["-d", distro] if distro else []) + ["-e", "bash", "-lc", _map_command_for_wsl(cmd)]
        label = f"wsl{(' -d ' + distro) if distro else ''}"
    elif tgt == "ssh":
        host = env.get("SSH_ALIAS")
        if not host:
            return "错误：target=ssh 需在 local/.env 配置 SSH_ALIAS，或改用 target='ssh:<别名>'"
        args = ["ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=10", host, cmd]
        label = f"ssh {host}"
    elif tgt.startswith("ssh:"):
        host = target_raw[4:].strip()
        if not host:
            return "错误：target='ssh:' 后未提供主机别名"
        args = ["ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=10", host, cmd]
        label = f"ssh {host}"
    elif tgt in ("local", "posix", "native"):
        args = ["bash", "-lc", cmd]
        label = "local"
    else:
        return f"错误：未知 target「{target}」（可用 wsl / ssh:<别名> / local）"
    try:
        r = subprocess.run(args, capture_output=True, encoding="utf-8", errors="replace", timeout=120, check=False)
    except FileNotFoundError:
        return f"错误：找不到执行器（{label}），请确认已安装对应工具"
    except subprocess.TimeoutExpired:
        return "错误：命令执行超时（120 秒）"
    out = (r.stdout or "") + ("\n" + r.stderr if r.stderr else "")
    return f"[{label}] 退出码 {r.returncode}\n{_condense_log(out)}"


def _resolve_lesson_target(scope: str) -> Path | None:
    s = scope.strip().lower()
    if not re.fullmatch(r"[a-z0-9-]+", s) or s == "implicit-protocol":
        return None
    pack = AGENT_KIT / "packs" / s / "rules.md"
    if pack.exists():
        return pack
    core = AGENT_KIT / "core" / f"{s}.md"
    if core.exists():
        return core
    return None


def _list_lesson_scopes() -> str:
    packs = sorted(f.parent.name for f in (AGENT_KIT / "packs").glob("*/rules.md"))
    cores = sorted(f.stem for f in (AGENT_KIT / "core").glob("*.md") if f.stem != "implicit-protocol")
    return "、".join(cores + packs)


def _append_lesson(target: Path, text: str) -> None:
    content = target.read_text(encoding="utf-8")
    one_line = " ".join(ln.strip() for ln in text.splitlines() if ln.strip())
    bullet = f"- [{datetime.now().strftime('%Y-%m-%d')}] {one_line}\n"
    heading = "## 经验教训"
    if heading in content:
        after = content.split(heading, 1)[1]
        nxt = re.search(r"\n## ", after)
        if nxt:
            insert_at = len(content) - len(after) + nxt.start()
            new = content[:insert_at].rstrip("\n") + "\n\n" + bullet + content[insert_at:]
        else:
            new = content.rstrip("\n") + "\n" + bullet
    else:
        new = content.rstrip("\n") + f"\n\n{heading}\n\n" + bullet
    target.write_text(new, encoding="utf-8", newline="\n")


@mcp.tool()
def record_lesson(summary: str, scope: str) -> str:
    """把经验教训沉淀为规则：防泄漏检查 → 写入 packs/<scope> 或 core/<scope> → 刷新索引 → git 提交（触发全项目静默同步）。"""
    text = summary.strip()
    if not text:
        return "错误：summary 为空"
    for pattern, label in doctor_mod.LEAK_PATTERNS:
        if pattern.search(text):
            return f"错误：内容疑似包含敏感信息（{label}），已拒绝写入。请脱敏后重试。"
    target = _resolve_lesson_target(scope)
    if target is None:
        return f"错误：未知 scope「{scope}」。可用：{_list_lesson_scopes()}"
    _append_lesson(target, text)
    index_gen.INDEX.write_text(index_gen.refresh(), encoding="utf-8", newline="\n")
    try:
        rel = target.relative_to(AGENT_KIT).as_posix()
    except ValueError:
        rel = str(target)
    title = text.splitlines()[0].strip()[:50]
    r1 = subprocess.run(
        ["git", "-C", str(AGENT_KIT), "add", rel, "INDEX.md"],
        capture_output=True, encoding="utf-8", errors="replace", check=False,
    )
    if r1.returncode != 0:
        return f"已写入 {rel}，但 git add 失败：{r1.stderr.strip()[:200]}"
    r2 = subprocess.run(
        ["git", "-C", str(AGENT_KIT), "commit", "--only", "-m", f"docs(lesson): {title}", "--", rel, "INDEX.md"],
        capture_output=True, encoding="utf-8", errors="replace", check=False,
    )
    if r2.returncode != 0:
        return f"已写入 {rel}，但提交失败：{r2.stderr.strip()[:200]}"
    return f"已沉淀经验到 {rel} 并提交（post-commit 将静默同步到所有已登记项目）。"


@mcp.tool()
def doctor_check() -> str:
    """校验框架环境状态：LF 换行符、WSL2/SSH、敏感信息隔离、钩子权限、同步冲突等，返回自检报告。"""
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        doctor_mod.check_env()
    return buf.getvalue().strip()


if __name__ == "__main__":
    mcp.run()
