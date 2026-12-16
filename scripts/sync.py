"""agent-kit 同步器：把 core/ + packs/ 规则编译成各工具真实产物。

模式（由 adapters/targets.yaml 驱动）：
- concat：常驻入口规则拼接为根级 AGENTS.md（≤150 行，Codex / Antigravity / Workbuddy 共用）。
- sync_dir：主题规则受控拷贝到各工具 rules 目录（Antigravity .agents/rules/、Workbuddy .codebuddy/rules/）。

DeepSeek harness 走 MCP 网关（get_rules / get_handoff），不生成项目级文件。

漂移检测：SHA-256 比对，不粗暴覆盖他人修改（冲突写 .conflict）。

状态同步模式（--state-sync / adapters/targets.yaml 的 state_sync）：
- local（默认）：.agent-state/ 不入库，仅本机可见；其他机器/Agent 无法直接续上交接。
- tracked：.agent-state/ 随业务项目入库共享，clone/pull 即可接棒（有历史噪音与合并冲突风险）。
- external：状态存外部 Git 仓库（Phase 2，需配置 external_state_dir）。

用法：
  python scripts/sync.py --project <项目路径> [--state-sync local|tracked|external]
  python scripts/sync.py --all
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import subprocess
import sys
from pathlib import Path

import yaml

AGENT_KIT = Path(__file__).resolve().parents[1]
CONFIG_PATH = AGENT_KIT / "adapters" / "targets.yaml"
OVERRIDE_PATH = AGENT_KIT / "local" / "targets.override.yaml"
LOCAL_REGISTRY = AGENT_KIT / "local" / "registry.json"

STACK_DETECTORS = [
    ("web", ["package.json"]),
    ("python", ["pyproject.toml", "requirements.txt", "setup.py"]),
]

GENERATED_BANNER = "<!-- 本文件由 agent-kit 自动生成，勿手改。修改 agent-kit 的 core/ 后提交即自动更新。 -->"

MAX_ENTRY_LINES = 150
# 常驻入口估算 Token 上限（按 4 字符 ≈ 1 token 粗算，可用 CLI --max-entry-tokens 覆盖）
MAX_ENTRY_TOKENS = 4000

GITATTRIBUTES_CONTENT = "# 统一行尾 LF，防止 Windows CRLF 污染跨平台文件\n* text=auto eol=lf\n"


def _sha256(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _deep_merge(base: dict, override: dict) -> dict:
    out = dict(base)
    for k, v in override.items():
        if k in out and isinstance(out[k], dict) and isinstance(v, dict):
            out[k] = _deep_merge(out[k], v)
        else:
            out[k] = v
    return out


def load_config() -> dict:
    config = yaml.safe_load(CONFIG_PATH.read_text(encoding="utf-8"))
    if OVERRIDE_PATH.exists():
        override = yaml.safe_load(OVERRIDE_PATH.read_text(encoding="utf-8")) or {}
        config = _deep_merge(config, override)
    return config


def load_preferences() -> str:
    p = AGENT_KIT / "local" / "preferences.md"
    return p.read_text(encoding="utf-8") if p.exists() else ""


def detect_stacks(project: Path) -> list[str]:
    stacks = [name for name, markers in STACK_DETECTORS if any((project / m).exists() for m in markers)]
    # data：有 notebooks/ 目录或 Jupyter 笔记本才判，裸 data/ 目录不误判
    if (project / "notebooks").is_dir() or list(project.glob("*.ipynb")):
        stacks.append("data")
    return stacks


def collect_entry_files(config: dict) -> list[Path]:
    return [AGENT_KIT / rel for rel in config.get("core_files", [])]


def collect_topic_files(config: dict, stacks: list[str]) -> list[tuple[Path, str]]:
    items: list[tuple[Path, str]] = []
    for rel in config.get("rule_files", []):
        f = AGENT_KIT / rel
        items.append((f, f.name))
    pack_map = config.get("pack_map", {})
    for stack in stacks:
        for rel in pack_map.get(stack, []):
            f = AGENT_KIT / rel
            # pack 规则文件在子目录（packs/<stack>/rules.md），目标名取父目录名避免同名冲突
            dest = f.parent.name + ".md" if f.name == "rules.md" else f.name
            items.append((f, dest))
    return items


def build_rules_text(rule_files: list[Path]) -> str:
    parts = []
    for f in rule_files:
        if not f.exists():
            continue
        rel = f.relative_to(AGENT_KIT).as_posix()
        body = f.read_text(encoding="utf-8").rstrip("\n")
        parts.append(f"<!-- ==== {rel} ==== -->\n\n{body}")
    return "\n\n\n".join(parts)


def _estimate_tokens(text: str) -> int:
    """按 4 字符 ≈ 1 token 粗估（OpenAI/Claude 常用粗估，避免引入精确 tokenizer 依赖）。"""
    return len(text) // 4


def _check_entry_budget(
    output_name: str,
    text: str,
    max_lines: int,
    max_tokens: int,
    warn: bool,
) -> dict:
    """检查常驻入口预算（行数 + 估算 token）；任一超限打印 [预算预警]（非致命，不阻断同步）。"""
    n_lines = text.count("\n") + 1
    n_tokens = _estimate_tokens(text)
    issues: list[str] = []
    if n_lines > max_lines:
        issues.append(f"行数 {n_lines} > {max_lines}")
    if n_tokens > max_tokens:
        issues.append(f"估算 token {n_tokens} > {max_tokens}")
    if issues and warn:
        detail = "；".join(issues)
        print(
            f"[预算预警] 常驻入口 {output_name}: {detail}。请精简 core_files，把详细规则下沉到 packs/ 按需拉取。",
            file=sys.stderr,
        )
    return {
        "output": output_name,
        "lines": n_lines,
        "tokens": n_tokens,
        "over": bool(issues),
        "issues": issues,
    }


def _load_manifest(path: Path) -> dict:
    if path.exists():
        return json.loads(path.read_text(encoding="utf-8"))
    return {"files": {}}


def _save_manifest(path: Path, manifest: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8", newline="\n")


def _cleanup_sidecars(output: Path) -> None:
    for suffix in (".conflict", ".pending"):
        p = output.with_name(output.name + suffix)
        if p.exists():
            p.unlink()


def _write_guarded(output: Path, content: str, manifest: dict, project: Path) -> dict:
    rel = output.relative_to(project).as_posix()
    files = manifest.setdefault("files", {})
    new_hash = _sha256(content)
    entry = files.get(rel)

    if output.exists():
        current_hash = _sha256(output.read_text(encoding="utf-8"))
        if current_hash == new_hash:
            # 内容与待写入完全一致（如机器 B 拉取后本机无 manifest）：直接补录，不误报冲突
            files[rel] = {"sha256": new_hash}
            _cleanup_sidecars(output)
            return {"output": rel, "status": "unchanged"}
        recorded_hash = entry.get("sha256") if entry else None
        if recorded_hash is None or current_hash != recorded_hash:
            # 漂移：产物被外部修改或来源未知，不覆盖
            output.with_name(output.name + ".conflict").write_text(
                "# agent-kit 同步冲突\n\n"
                f"产物 `{rel}` 已被外部修改，agent-kit 未覆盖以避免丢失你的改动。\n\n"
                "处理：\n"
                "1. 若你的改动应保留：合并回 agent-kit 的 core/ 或 packs/，再删除本文件。\n"
                f"2. 若想恢复生成版本：删除 `{rel}` 与本文件，重新同步。\n\n"
                f"agent-kit 待写入内容见 `{rel}.pending`。\n",
                encoding="utf-8",
                newline="\n",
            )
            output.with_name(output.name + ".pending").write_text(content, encoding="utf-8", newline="\n")
            return {"output": rel, "status": "conflict"}

    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(content, encoding="utf-8", newline="\n")
    files[rel] = {"sha256": new_hash}
    _cleanup_sidecars(output)
    return {"output": rel, "status": "written"}


def _prune_managed(out_dir: Path, managed: set[str], manifest: dict, project: Path) -> list[str]:
    """清理不再由 agent-kit 托管的旧文件（源规则被删除/重命名）。"""
    prefix = out_dir.relative_to(project).as_posix().rstrip("/") + "/"
    files = manifest.setdefault("files", {})
    removed = []
    for rel in list(files):
        if rel.startswith(prefix) and rel not in managed:
            p = project / rel
            if p.exists():
                p.unlink()
            del files[rel]
            removed.append(rel)
    return removed


def _sync_dir(adapter: dict, topic_files: list[tuple[Path, str]], project: Path, manifest: dict) -> list:
    out_dir = project / adapter["output"]
    results = []
    managed: set[str] = set()
    for f, dest_name in topic_files:
        if not f.exists():
            continue
        dest = out_dir / dest_name
        managed.add(dest.relative_to(project).as_posix())
        # 规则目录随业务项目入库共享，统一受控拷贝（真实文本文件，跨平台/多机不产生死链）
        results.append(_write_guarded(dest, f.read_text(encoding="utf-8"), manifest, project))
    for rel in _prune_managed(out_dir, managed, manifest, project):
        results.append({"output": rel, "status": "removed"})
    return results


def _ensure_gitignore(project: Path, config: dict) -> None:
    gi = project / ".gitignore"
    lines = gi.read_text(encoding="utf-8").splitlines() if gi.exists() else []
    mode = config.get("state_sync", "local")
    # 移除旧的 agent-kit 状态条目与其注释行，按当前 state_sync 模式重加
    cleaned = [
        ln
        for ln in lines
        if ln.strip() not in (".agent-state/", ".agent-kit/")
        and not ln.strip().startswith("# agent-kit 生成")
    ]
    entries = [".agent-kit/"] + ([".agent-state/"] if mode == "local" else [])
    missing = [n for n in entries if n not in cleaned]
    if cleaned == lines and not missing:
        return
    out = "\n".join(cleaned).rstrip("\n")
    if out:
        out += "\n\n"
    if missing:
        out += "# agent-kit 生成的内部状态（不入库；规则产物 AGENTS.md / .agents/rules / .codebuddy/rules 正常入库）\n"
        for n in missing:
            out += n + "\n"
    gi.write_text(out, encoding="utf-8", newline="\n")


def _ensure_gitattributes(project: Path) -> None:
    """确保业务项目锁定 LF 行尾，避免 checkout 时 CRLF 转换导致漂移误报。已有则尊重不覆盖。"""
    ga = project / ".gitattributes"
    if not ga.exists():
        ga.write_text(GITATTRIBUTES_CONTENT, encoding="utf-8", newline="\n")


def sync_project(
    project: Path,
    config: dict,
    max_entry_tokens: int = MAX_ENTRY_TOKENS,
    warn_token_budget: bool = True,
) -> dict:
    stacks = detect_stacks(project)
    entry_files = collect_entry_files(config)
    topic_files = collect_topic_files(config, stacks)
    entry_text = build_rules_text(entry_files)

    work_dir = project / config["work_dir"]
    state_dir = project / config["state_dir"]
    manifest_file = work_dir / "manifest.json"
    work_dir.mkdir(parents=True, exist_ok=True)
    if config.get("state_sync", "local") != "external":
        state_dir.mkdir(parents=True, exist_ok=True)

    manifest = _load_manifest(manifest_file)

    results = []
    budget_warnings: list[dict] = []
    for adapter in config["adapters"].values():
        mode = adapter["mode"]
        if mode == "concat":
            text = GENERATED_BANNER + "\n\n" + entry_text + "\n"
            output = project / adapter["output"]
            results.append(_write_guarded(output, text, manifest, project))
            warn = _check_entry_budget(
                adapter["output"], text, MAX_ENTRY_LINES, max_entry_tokens, warn_token_budget
            )
            if warn["over"]:
                budget_warnings.append(warn)
        elif mode == "sync_dir":
            results.extend(_sync_dir(adapter, topic_files, project, manifest))
        else:
            print(f"跳过未知模式：{mode}（adapter={adapter}）", file=sys.stderr)

    if budget_warnings:
        manifest["budget_warnings"] = budget_warnings
    else:
        manifest.pop("budget_warnings", None)
    _save_manifest(manifest_file, manifest)
    _ensure_gitignore(project, config)
    _ensure_gitattributes(project)
    return {"stacks": stacks, "results": results}


def _git_remote_url(project: Path) -> str | None:
    try:
        out = subprocess.run(
            ["git", "-C", str(project), "remote", "get-url", "origin"],
            capture_output=True,
            text=True,
            check=False,
        )
        if out.returncode == 0 and out.stdout.strip():
            return out.stdout.strip()
    except OSError:
        pass
    return None


def _project_id(project: Path) -> str:
    url = _git_remote_url(project)
    if url:
        n = re.sub(r"^https?://", "", url).rstrip("/")
        n = re.sub(r"^git@", "", n).replace(":", "/")
        return n[:-4] if n.endswith(".git") else n
    return "local_" + hashlib.sha256(str(project.resolve()).encode("utf-8")).hexdigest()[:12]


def register_project(project: Path) -> None:
    LOCAL_REGISTRY.parent.mkdir(parents=True, exist_ok=True)
    data = json.loads(LOCAL_REGISTRY.read_text(encoding="utf-8")) if LOCAL_REGISTRY.exists() else {}
    projects = data.setdefault("projects", [])
    pid = _project_id(project)
    path = str(project)
    # 迁移旧格式：纯字符串路径 → {"id": ..., "path": ...}
    projects = [{"id": _project_id(Path(p)), "path": p} if isinstance(p, str) else p for p in projects]
    data["projects"] = projects
    exists = any(isinstance(p, dict) and (p.get("id") == pid or p.get("path") == path) for p in projects)
    if not exists:
        projects.append({"id": pid, "path": path})
    LOCAL_REGISTRY.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8", newline="\n")


def prune_registry() -> int:
    """清理 local/registry.json 中已失效的项目路径；顺带把历史遗留的 local: 冒号 ID 归一化为 local_。"""
    if not LOCAL_REGISTRY.exists():
        print("local/registry.json 不存在")
        return 0
    data = json.loads(LOCAL_REGISTRY.read_text(encoding="utf-8"))
    projects = data.get("projects", [])
    kept: list[dict] = []
    removed: list = []
    for p in projects:
        if isinstance(p, str):
            p = {"id": _project_id(Path(p)), "path": p}  # 迁移旧格式
        elif not isinstance(p, dict):
            removed.append(p)
            continue
        pid = p.get("id", "")
        if isinstance(pid, str) and pid.startswith("local:"):
            p["id"] = "local_" + pid[len("local:"):]  # 归一化冒号 ID（NTFS 非法字符）
        path = p.get("path", "")
        if path and Path(path).expanduser().exists():
            kept.append(p)
        else:
            removed.append(p)
    data["projects"] = kept
    LOCAL_REGISTRY.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8", newline="\n")
    for p in removed:
        print(f"已剔除（不存在）：{p.get('path', p) if isinstance(p, dict) else p}")
    print(f"registry 清理完成：保留 {len(kept)} 项，剔除 {len(removed)} 项")
    return 0


def parse_index(index_path: Path) -> list[tuple[list[str], str]]:
    out = []
    for line in index_path.read_text(encoding="utf-8").splitlines():
        m = re.match(r"\|\s*(.+?)\s*\|\s*((?:core|packs)/[^\s|]+)\s*\|", line)
        if m:
            keywords = [k.strip() for k in m.group(1).split("/") if k.strip()]
            out.append((keywords, m.group(2)))
    return out


def read_index_help(index_path: Path) -> str:
    return "未命中关键词，规则索引如下：\n\n" + index_path.read_text(encoding="utf-8")


def _load_registry() -> list[str]:
    if not LOCAL_REGISTRY.exists():
        return []
    data = json.loads(LOCAL_REGISTRY.read_text(encoding="utf-8"))
    out = []
    for p in data.get("projects", []):
        out.append(p.get("path", "") if isinstance(p, dict) else p)
    return out


def _print_summary(project: Path, result: dict) -> None:
    stacks = ", ".join(result["stacks"]) if result["stacks"] else "（未识别，需确认）"
    print(f"[{project}] 技术栈: {stacks}")
    for r in result["results"]:
        print(f"  - [{r['status']:8s}] {r['output']}")


def main(argv: list[str] | None = None) -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
        sys.stderr.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(description="agent-kit 同步器")
    parser.add_argument("--project", type=str, help="业务项目根路径")
    parser.add_argument("--all", action="store_true", help="同步 local/registry.json 中登记的所有项目")
    parser.add_argument("--prune-registry", action="store_true", help="清理 registry 中失效项目路径并归一化旧 ID")
    parser.add_argument(
        "--warn-token-budget",
        action=argparse.BooleanOptionalAction,
        default=True,
        help="常驻入口超行数/Token 预算时输出预警（默认开启；--no-warn-token-budget 关闭）",
    )
    parser.add_argument(
        "--max-entry-tokens",
        type=int,
        default=MAX_ENTRY_TOKENS,
        help=f"常驻入口估算 Token 上限（默认 {MAX_ENTRY_TOKENS}）",
    )
    parser.add_argument(
        "--state-sync",
        type=str,
        default="local",
        choices=["local", "tracked", "external"],
        help="隐式交接状态同步模式：local=单机私有不入库；tracked=随业务项目入库共享；external=外部状态仓库（默认 local）",
    )
    args = parser.parse_args(argv)

    config = load_config()
    config["state_sync"] = args.state_sync

    if args.project:
        project = Path(args.project).expanduser().resolve()
        if not project.exists():
            print(f"错误：项目路径不存在 {project}", file=sys.stderr)
            return 1
        _print_summary(
            project,
            sync_project(
                project,
                config,
                max_entry_tokens=args.max_entry_tokens,
                warn_token_budget=args.warn_token_budget,
            ),
        )
        return 0

    if args.all:
        projects = _load_registry()
        if not projects:
            print("local/registry.json 未登记任何项目")
            return 0
        for p in projects:
            project = Path(p)
            if project.exists():
                _print_summary(
                    project,
                    sync_project(
                        project,
                        config,
                        max_entry_tokens=args.max_entry_tokens,
                        warn_token_budget=args.warn_token_budget,
                    ),
                )
            else:
                print(f"跳过（不存在）：{p}")
        return 0

    if args.prune_registry:
        return prune_registry()

    parser.print_help()
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
