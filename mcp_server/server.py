"""agent-kit MCP 服务：init_project / get_handoff / save_handoff / get_rules / run_on_linux / record_lesson / doctor_check。"""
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
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

import sync as sync_mod  # noqa: E402
import doctor as doctor_mod  # noqa: E402
import index_gen  # noqa: E402
import path_bridge  # noqa: E402

mcp = MCPServer("agent-kit")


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
    try:
        subprocess.run(
            ["git", "-C", str(root), "pull", "--ff-only"],
            capture_output=True, encoding="utf-8", errors="replace", timeout=15, check=False,
        )
    except subprocess.TimeoutExpired:
        pass


def _push_external_state(root: Path, project_id: str) -> None:
    """external 状态仓库后台 git add + commit + push（后台线程执行，不阻塞 MCP 响应）。"""
    if not (root / ".git").exists():
        return
    rel = f"{project_id}/.agent-state"

    def _run() -> None:
        try:
            subprocess.run(
                ["git", "-C", str(root), "add", rel],
                capture_output=True, encoding="utf-8", errors="replace", timeout=30, check=False,
            )
            subprocess.run(
                ["git", "-C", str(root), "commit", "-m", "chore(state): 更新隐式交接", "--", rel],
                capture_output=True, encoding="utf-8", errors="replace", timeout=30, check=False,
            )
            subprocess.run(
                ["git", "-C", str(root), "push"],
                capture_output=True, encoding="utf-8", errors="replace", timeout=30, check=False,
            )
        except subprocess.TimeoutExpired:
            pass

    threading.Thread(target=_run, daemon=True).start()


@mcp.tool()
def init_project(project_path: str, create_if_missing: bool = False) -> str:
    """把空白业务项目接入 agent-kit：识别技术栈，生成多端配置与隐式交接目录（目标目录默认须已存在）。"""
    project = Path(project_path).expanduser().resolve()
    if not project.exists():
        if not create_if_missing:
            return f"错误：项目目录不存在 {project}（若确需新建请显式传 create_if_missing=True）"
        project.mkdir(parents=True, exist_ok=True)
    config = sync_mod.load_config()
    result = sync_mod.sync_project(project, config)
    sync_mod.register_project(project)
    stacks = ", ".join(result["stacks"]) if result["stacks"] else "（未识别，需确认）"
    lines = [f"已接入 agent-kit：{project}", f"技术栈：{stacks}"]
    for r in result["results"]:
        lines.append(f"  [{r['status']}] {r['output']}")
    lines.append("提示：交接读 get_handoff，规则读 get_rules，收尾 save_handoff。")
    return "\n".join(lines)


@mcp.tool()
def get_handoff(project_path: str) -> str:
    """读取项目的隐式交接（.agent-state/ 下的 HANDOFF/DECISIONS/SPEC）与个人偏好。"""
    project = Path(project_path).expanduser().resolve()
    root = _external_state_root()
    if root is not None:
        _pull_external_state(root)  # external 模式：读取前先拉取远端最新状态
    state = _state_dir(project)
    parts = []
    prefs = sync_mod.load_preferences()
    if prefs:
        parts.append(f"===== 个人偏好（local/preferences.md）=====\n{prefs.rstrip()}")
    for name in ("HANDOFF.md", "DECISIONS.md", "SPEC.md"):
        f = state / name
        if f.exists():
            parts.append(f"===== {name} =====\n{f.read_text(encoding='utf-8')}")
    return "\n\n".join(parts) if parts else "（无交接记录）"


@mcp.tool()
def save_handoff(project_path: str, handoff: str = "", decisions: str = "", spec: str = "") -> str:
    """写入项目隐式交接：handoff / spec 覆写，decisions 追加（带时间戳分隔）。"""
    project = Path(project_path).expanduser().resolve()
    state = _state_dir(project)
    state.mkdir(parents=True, exist_ok=True)
    written = []
    if handoff:
        (state / "HANDOFF.md").write_text(handoff, encoding="utf-8", newline="\n")
        written.append("HANDOFF.md")
    if spec:
        (state / "SPEC.md").write_text(spec, encoding="utf-8", newline="\n")
        written.append("SPEC.md")
    if decisions:
        dfile = state / "DECISIONS.md"
        if dfile.exists():
            stamp = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
            sep = f"\n\n---\n<!-- 追加于 {stamp} -->\n\n"
            with dfile.open("a", encoding="utf-8", newline="\n") as fh:
                fh.write(sep + decisions.rstrip("\n") + "\n")
        else:
            dfile.write_text(decisions, encoding="utf-8", newline="\n")
        written.append("DECISIONS.md（追加）")
    if written:
        root = _external_state_root()
        if root is not None:
            _push_external_state(root, sync_mod._project_id(project))  # external 模式：后台提交并推送
    return "已写入 " + (", ".join(written) if written else "（未提供内容，无写入）")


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


def _load_env() -> dict[str, str]:
    """解析 local/.env（key=value，忽略注释/空行）。"""
    env: dict[str, str] = {}
    f = AGENT_KIT / "local" / ".env"
    if f.exists():
        for line in f.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            k, v = line.split("=", 1)
            env[k.strip()] = v.strip()
    return env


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
    env = _load_env()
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
