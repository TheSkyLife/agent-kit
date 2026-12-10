"""显式阶段状态机与 .agent-state 四层信息隔离存储（含并发锁、原子写入与按任务归档）。"""
from __future__ import annotations

import contextlib
import hashlib
import json
import os
import re
import sys
import tempfile
import threading
import time
import uuid
from datetime import datetime
from pathlib import Path

if sys.platform == "win32":
    import msvcrt
else:
    import fcntl

SCHEMA_VERSION = 1
DEFAULT_MAX_REVIEW_ROUNDS = 2

VALID_PHASES = (
    "planning",
    "implementing",
    "ready_for_review",
    "fixing",
    "done",
    "needs_human",
    "closed_by_human",
)
VALID_ROLES = ("auto", "implementer", "reviewer", "fixer", "all")
VALID_HANDOFF_MODES = ("append", "overwrite")
VALID_VERDICTS = ("approve", "request_changes")

_LOCKS_GUARD = threading.Lock()
_DIR_LOCKS: dict[str, threading.Lock] = {}

_SECTION_HEADER_RE = re.compile(r"^### \[task:([^\]]+)\]", re.MULTILINE)


def get_state_lock(state_dir: Path) -> threading.Lock:
    """按 state_dir 路径返回进程内互斥锁。"""
    key = str(state_dir.resolve())
    with _LOCKS_GUARD:
        lock = _DIR_LOCKS.get(key)
        if lock is None:
            lock = threading.Lock()
            _DIR_LOCKS[key] = lock
        return lock


@contextlib.contextmanager
def state_lock(state_dir: Path, timeout: float = 10.0):
    """跨线程 + 跨进程互斥锁（线程锁 + OS 文件锁 .lock），防止多 MCP 进程并发写丢失。"""
    state_dir.mkdir(parents=True, exist_ok=True)
    tlock = get_state_lock(state_dir)
    lock_file = state_dir / ".lock"
    with tlock:
        fh = lock_file.open("a+b")
        try:
            deadline = time.monotonic() + timeout
            acquired = False
            while True:
                try:
                    if sys.platform == "win32":
                        fh.seek(0)
                        msvcrt.locking(fh.fileno(), msvcrt.LK_NBLCK, 1)
                    else:
                        fcntl.flock(fh.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
                    acquired = True
                    break
                except OSError:
                    if time.monotonic() >= deadline:
                        raise TimeoutError(f"获取状态目录锁超时（{timeout}s）：{lock_file}")
                    time.sleep(0.02)
            yield
        finally:
            if acquired:
                try:
                    if sys.platform == "win32":
                        fh.seek(0)
                        msvcrt.locking(fh.fileno(), msvcrt.LK_UNLCK, 1)
                    else:
                        fcntl.flock(fh.fileno(), fcntl.LOCK_UN)
                except OSError:
                    pass
            fh.close()


def atomic_write_text(path: Path, content: str) -> None:
    """原子写入 UTF-8 (LF) 文本文件：先写同目录临时文件再 os.replace。"""
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(dir=str(path.parent), prefix=f".{path.name}.", suffix=".tmp")
    tmp_path = Path(tmp_name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as fh:
            fh.write(content)
        os.replace(tmp_path, path)
    except Exception:
        tmp_path.unlink(missing_ok=True)
        raise


def _now_iso() -> str:
    return datetime.now().strftime("%Y-%m-%dT%H:%M:%S")


def _now_stamp() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def default_task_id() -> str:
    return f"task-{datetime.now().strftime('%Y%m%d-%H%M%S')}"


def new_review_request_id() -> str:
    return f"req-{uuid.uuid4().hex[:12]}"


def default_state(
    phase: str = "planning",
    last_author: str = "",
    task_id: str = "",
    max_review_rounds: int = DEFAULT_MAX_REVIEW_ROUNDS,
) -> dict:
    return {
        "schema_version": SCHEMA_VERSION,
        "task_id": task_id or default_task_id(),
        "phase": phase,
        "last_author": last_author,
        "review_round": 0,
        "max_review_rounds": max_review_rounds,
        "review_request_id": "",
        "evidence_status": "missing",
        "needs_human_reason": "",
        "updated_at": _now_iso(),
    }


def load_state(state_dir: Path) -> dict | None:
    """读取 STATE.json；不存在或损坏时返回 None。"""
    f = state_dir / "STATE.json"
    if not f.exists():
        return None
    try:
        data = json.loads(f.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None
    return data if isinstance(data, dict) else None


def save_state(state_dir: Path, state: dict) -> dict:
    """原子写入 STATE.json（UTF-8 无 BOM + LF）。"""
    out = dict(state)
    out.setdefault("schema_version", SCHEMA_VERSION)
    out.setdefault("task_id", default_task_id())
    out.setdefault("max_review_rounds", DEFAULT_MAX_REVIEW_ROUNDS)
    out.setdefault("review_round", 0)
    out.setdefault("evidence_status", "missing")
    out.setdefault("needs_human_reason", "")
    out["updated_at"] = _now_iso()
    atomic_write_text(
        state_dir / "STATE.json",
        json.dumps(out, ensure_ascii=False, indent=2) + "\n",
    )
    return out


def archive_task_artifacts(state_dir: Path, old_task_id: str) -> list[Path]:
    """将旧任务的 HANDOFF.md / REVIEW.md 归档到 .agent-state/archive/，并清理旧 EVIDENCE，避免污染新任务。"""
    safe_id = re.sub(r"[^a-zA-Z0-9._-]+", "_", old_task_id or "legacy")
    archive_dir = state_dir / "archive"
    archived: list[Path] = []
    for name in ("HANDOFF.md", "REVIEW.md"):
        src = state_dir / name
        if not src.exists():
            continue
        archive_dir.mkdir(parents=True, exist_ok=True)
        stem = name.removesuffix(".md")
        target = archive_dir / f"{stem}-{safe_id}.md"
        if target.exists():
            target = archive_dir / f"{stem}-{safe_id}-{datetime.now().strftime('%H%M%S')}.md"
        atomic_write_text(target, src.read_text(encoding="utf-8"))
        src.unlink(missing_ok=True)
        archived.append(target)
    for ev_name in ("EVIDENCE.md", "EVIDENCE.json"):
        (state_dir / ev_name).unlink(missing_ok=True)
    return archived


def compute_review_version(
    state_dir: Path,
    task_id: str,
    code_fingerprint: str,
    review_request_id: str = "",
) -> str:
    """基于固定 JSON 结构计算审查版本：绑定 task_id + review_request_id + code_fingerprint + SPEC/DECISIONS 摘要。"""
    spec_file = state_dir / "SPEC.md"
    dec_file = state_dir / "DECISIONS.md"
    spec_sha = hashlib.sha256(spec_file.read_bytes()).hexdigest() if spec_file.exists() else ""
    dec_sha = hashlib.sha256(dec_file.read_bytes()).hexdigest() if dec_file.exists() else ""
    payload = json.dumps(
        {
            "v": 1,
            "task_id": task_id,
            "review_request_id": review_request_id,
            "code_fingerprint": code_fingerprint,
            "spec_sha256": spec_sha,
            "decisions_sha256": dec_sha,
        },
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
    )
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()[:16]


def resolve_role(role: str, state: dict | None) -> str:
    """将 role（含 auto）解析为具体角色视角。"""
    r = (role or "auto").strip().lower()
    if r not in VALID_ROLES:
        raise ValueError(f"未知 role「{role}」，可用：{', '.join(VALID_ROLES)}")
    if r != "auto":
        return r
    if not state:
        return "implementer"
    phase = state.get("phase", "")
    if phase == "ready_for_review":
        return "reviewer"
    if phase == "fixing":
        return "fixer"
    return "implementer"


def format_state_banner(
    state: dict | None,
    effective_role: str,
    live_evidence_status: str = "",
    review_version: str = "",
) -> str:
    """生成顶部状态摘要与视角边界提示（含 task_id 与 review_version）。"""
    lines = ["===== STATE（阶段状态）====="]
    if state:
        phase = state.get("phase", "unknown")
        task_id = state.get("task_id") or "（未设置）"
        rnd = state.get("review_round", 0)
        max_rnd = state.get("max_review_rounds", DEFAULT_MAX_REVIEW_ROUNDS)
        author = state.get("last_author") or "（未记录）"
        ev_status = live_evidence_status or state.get("evidence_status") or "missing"
        req_id = state.get("review_request_id", "")
        req_part = f" | review_request_id: {req_id}" if req_id else ""
        ver_part = f" | review_version: {review_version}" if review_version else ""
        lines.append(
            f"task_id: {task_id} | phase: {phase} | role: {effective_role} | "
            f"review_round: {rnd}/{max_rnd} | evidence: {ev_status}{req_part}{ver_part} | last_author: {author}"
        )
        reason = state.get("needs_human_reason", "")
        if reason:
            lines.append(f"needs_human_reason: {reason}")
        closed = state.get("closed_reason", "")
        if closed:
            lines.append(f"closed_reason: {closed}")
    else:
        lines.append(f"phase: （未初始化） | role: {effective_role}")

    if effective_role == "reviewer":
        lines.append("（盲审视角：MCP 视图已过滤 HANDOFF.md，请仅依据 SPEC / DECISIONS / git diff / EVIDENCE 独立审查）")
    elif effective_role == "fixer":
        lines.append("（修复视角：请优先解决 REVIEW.md 中的 Blocker，完成后重新提交 ready_for_review）")
    return "\n".join(lines)


def write_handoff_section(
    state_dir: Path,
    handoff: str,
    author: str = "",
    task_id: str = "",
    mode: str = "append",
) -> str:
    """在互斥锁下原子写入 HANDOFF.md：默认按 [task_id][author][时间戳] 分段追加，支持显式 overwrite。"""
    m = (mode or "append").strip().lower()
    if m not in VALID_HANDOFF_MODES:
        raise ValueError(f"未知 handoff_mode「{mode}」，可用：{', '.join(VALID_HANDOFF_MODES)}")

    hfile = state_dir / "HANDOFF.md"
    body = handoff.rstrip("\n") + "\n"
    tag_author = (author or "").strip() or "unknown"
    tag_task = (task_id or "").strip()
    header = f"### [task:{tag_task}] [{tag_author}] {_now_stamp()}\n\n" if tag_task else (
        f"### [{tag_author}] {_now_stamp()}\n\n" if (author or "").strip() else ""
    )

    if m == "overwrite" or not hfile.exists():
        atomic_write_text(hfile, header + body)
        return "HANDOFF.md"

    existing = hfile.read_text(encoding="utf-8").rstrip("\n")
    sep_header = header or f"### [{tag_author}] {_now_stamp()}\n\n"
    atomic_write_text(hfile, existing + "\n\n---\n" + sep_header + body)
    return "HANDOFF.md（追加）"


def filter_handoff_for_task(raw: str, task_id: str) -> str:
    """读取 HANDOFF.md 时优先仅返回当前 task_id 的分段，避免历史持续膨胀；无分段标记时原样返回。"""
    if not task_id or not _SECTION_HEADER_RE.search(raw):
        return raw
    blocks = re.split(r"\n---\n(?=#+ \[task:)", raw)
    matched = [b for b in blocks if f"[task:{task_id}]" in b.splitlines()[0]]
    return "\n\n---\n".join(matched) if matched else raw


def append_review_entry(
    state_dir: Path,
    round_num: int,
    verdict: str,
    blockers: list[str],
    suggestions: list[str],
    summary: str = "",
    reviewer: str = "reviewer",
    task_id: str = "",
    code_fingerprint: str = "",
    evidence_status: str = "",
) -> None:
    """按轮次原子追加写入 REVIEW.md（绑定 task_id、代码指纹与证据状态）。"""
    rfile = state_dir / "REVIEW.md"
    meta_tags = [f"Round {round_num}", verdict, reviewer or "reviewer"]
    if task_id:
        meta_tags.append(f"task:{task_id}")
    if code_fingerprint:
        meta_tags.append(f"fp:{code_fingerprint}")
    if evidence_status:
        meta_tags.append(f"evidence:{evidence_status}")
    meta_tags.append(_now_stamp())
    lines = ["## " + " | ".join(meta_tags)]
    if summary.strip():
        lines.append("")
        lines.append(summary.strip())
    lines.append("")
    lines.append("### Blocker")
    if blockers:
        lines.extend(f"- {item.strip()}" for item in blockers if item.strip())
    else:
        lines.append("- （无）")
    lines.append("")
    lines.append("### Suggestion")
    if suggestions:
        lines.extend(f"- {item.strip()}" for item in suggestions if item.strip())
    else:
        lines.append("- （无）")
    block = "\n".join(lines) + "\n"

    if rfile.exists():
        existing = rfile.read_text(encoding="utf-8").rstrip("\n")
        atomic_write_text(rfile, existing + "\n\n---\n\n" + block)
    else:
        atomic_write_text(rfile, block)


def build_handoff_view(
    state_dir: Path,
    role: str = "auto",
    preferences: str = "",
    live_evidence_status: str = "",
    review_version: str = "",
) -> str:
    """按角色视角组装四层隔离后的交接内容。"""
    state = load_state(state_dir)
    effective_role = resolve_role(role, state)
    parts: list[str] = []

    if state is not None or effective_role == "reviewer":
        parts.append(
            format_state_banner(
                state,
                effective_role,
                live_evidence_status=live_evidence_status,
                review_version=review_version,
            )
        )

    if effective_role == "reviewer":
        # 盲审视角：物理屏蔽 HANDOFF.md
        file_order = ("SPEC.md", "DECISIONS.md", "EVIDENCE.md", "REVIEW.md")
    else:
        if preferences:
            parts.append(f"===== 个人偏好（local/preferences.md）=====\n{preferences.rstrip()}")
        file_order = ("HANDOFF.md", "DECISIONS.md", "SPEC.md", "EVIDENCE.md", "REVIEW.md")

    current_task = (state or {}).get("task_id", "")
    for name in file_order:
        f = state_dir / name
        if f.exists():
            text = f.read_text(encoding="utf-8")
            if name == "HANDOFF.md" and effective_role != "all" and current_task:
                text = filter_handoff_for_task(text, current_task)
            parts.append(f"===== {name} =====\n{text}")

    return "\n\n".join(parts) if parts else "（无交接记录）"
