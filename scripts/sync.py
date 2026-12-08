"""agent-kit 同步器：把 core/ + packs/ 规则编译成四端产物。

模式（由 adapters/targets.yaml 驱动）：
- concat：按顺序拼接规则为单一文件（Codex AGENTS.md、Workbuddy）。
- template：用模板渲染（DeepSeek Harness）。
- sync_dir：目录受控拷贝（Antigravity）。

漂移检测：SHA-256 比对，不粗暴覆盖他人修改（冲突写 .conflict）。

用法：
  python scripts/sync.py --project <项目路径>
  python scripts/sync.py --all
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
from datetime import datetime
from pathlib import Path

import yaml

AGENT_KIT = Path(__file__).resolve().parents[1]
CONFIG_PATH = AGENT_KIT / "adapters" / "targets.yaml"
LOCAL_REGISTRY = AGENT_KIT / "local" / "registry.json"

STACK_DETECTORS = [
    ("web", ["package.json"]),
    ("python", ["pyproject.toml", "requirements.txt", "setup.py"]),
    ("data", ["notebooks", "data"]),
]

GENERATED_BANNER = "<!-- 本文件由 agent-kit 自动生成，勿手改。修改 core/ 或 packs/ 后提交即自动更新。 -->"

ANTIGRAVITY_README = """# Antigravity 规则目录（由 agent-kit 生成，勿手改）

本目录镜像 agent-kit 的 core/ 与 packs/ 规则，供 Antigravity 读取。
改 agent-kit 的 core/ 或 packs/ 后提交即自动更新。
"""


def _sha256(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def load_config() -> dict:
    with CONFIG_PATH.open("r", encoding="utf-8") as f:
        return yaml.safe_load(f)


def detect_stacks(project: Path) -> list[str]:
    stacks = [name for name, markers in STACK_DETECTORS if any((project / m).exists() for m in markers)]
    return stacks or ["python"]


def collect_rule_files(config: dict, stacks: list[str]) -> list[Path]:
    files = [AGENT_KIT / rel for rel in config.get("core_files", [])]
    pack_map = config.get("pack_map", {})
    for stack in stacks:
        for rel in pack_map.get(stack, []):
            files.append(AGENT_KIT / rel)
    return files


def build_rules_text(rule_files: list[Path]) -> str:
    parts = []
    for f in rule_files:
        if not f.exists():
            continue
        rel = f.relative_to(AGENT_KIT).as_posix()
        body = f.read_text(encoding="utf-8").rstrip("\n")
        parts.append(f"<!-- ==== {rel} ==== -->\n\n{body}")
    return "\n\n\n".join(parts)


def render_template(template_path: Path, variables: dict) -> str:
    text = template_path.read_text(encoding="utf-8")
    for key, value in variables.items():
        text = text.replace("{{ " + key + " }}", value).replace("{{" + key + "}}", value)
    return text


def _indent(text: str, prefix: str) -> str:
    return "\n".join(prefix + line if line else line for line in text.splitlines())


def _load_manifest(path: Path) -> dict:
    if path.exists():
        return json.loads(path.read_text(encoding="utf-8"))
    return {"files": {}}


def _save_manifest(path: Path, manifest: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8", newline="\n")


def _write_guarded(output: Path, content: str, manifest: dict, project: Path) -> dict:
    rel = output.relative_to(project).as_posix()
    files = manifest.setdefault("files", {})
    new_hash = _sha256(content)
    entry = files.get(rel)

    if output.exists():
        current_hash = _sha256(output.read_text(encoding="utf-8"))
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
    files[rel] = {"sha256": new_hash, "updated_at": datetime.now().isoformat(timespec="seconds")}
    return {"output": rel, "status": "written"}


def _sync_dir(adapter: dict, rule_files: list[Path], project: Path, manifest: dict) -> list:
    out_dir = project / adapter["output"]
    results = []
    for f in rule_files:
        if not f.exists():
            continue
        rel = f.relative_to(AGENT_KIT).as_posix()
        dest = out_dir / rel
        results.append(_write_guarded(dest, f.read_text(encoding="utf-8"), manifest, project))
    results.append(_write_guarded(out_dir / "README.md", ANTIGRAVITY_README, manifest, project))
    return results


def _ensure_gitignore(project: Path) -> None:
    gi = project / ".gitignore"
    lines = gi.read_text(encoding="utf-8").splitlines() if gi.exists() else []
    needed = [".agent-state/", ".agent-kit/"]
    missing = [n for n in needed if n not in lines]
    if not missing:
        return
    with gi.open("a", encoding="utf-8", newline="\n") as f:
        if lines and lines[-1].strip() != "":
            f.write("\n")
        f.write("# agent-kit 生成的同步产物（不入库）\n")
        for n in missing:
            f.write(n + "\n")


def sync_project(project: Path, config: dict) -> dict:
    stacks = detect_stacks(project)
    rule_files = collect_rule_files(config, stacks)
    rules_text = build_rules_text(rule_files)

    work_dir = project / config["work_dir"]
    state_dir = project / config["state_dir"]
    manifest_file = work_dir / "manifest.json"
    work_dir.mkdir(parents=True, exist_ok=True)
    state_dir.mkdir(parents=True, exist_ok=True)

    manifest = _load_manifest(manifest_file)
    variables = {
        "GENERATED_AT": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "PROJECT_NAME": project.name,
        "STACKS": ", ".join(stacks),
    }

    results = []
    for adapter in config["adapters"].values():
        mode = adapter["mode"]
        if mode == "sync_dir":
            results.extend(_sync_dir(adapter, rule_files, project, manifest))
            continue
        output = project / adapter["output"]
        if mode == "concat":
            text = GENERATED_BANNER + "\n\n" + rules_text + "\n"
        elif mode == "template":
            tpl = AGENT_KIT / adapter["template"]
            text = render_template(tpl, {**variables, "RULES": _indent(rules_text, "    ")})
        else:
            print(f"跳过未知模式：{mode}（adapter={adapter}）", file=sys.stderr)
            continue
        results.append(_write_guarded(output, text, manifest, project))

    _save_manifest(manifest_file, manifest)
    _ensure_gitignore(project)
    return {"stacks": stacks, "results": results}


def register_project(project: Path) -> None:
    LOCAL_REGISTRY.parent.mkdir(parents=True, exist_ok=True)
    data = json.loads(LOCAL_REGISTRY.read_text(encoding="utf-8")) if LOCAL_REGISTRY.exists() else {}
    projects = data.setdefault("projects", [])
    p = str(project)
    if p not in projects:
        projects.append(p)
    LOCAL_REGISTRY.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8", newline="\n")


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
    return data.get("projects", [])


def _print_summary(project: Path, result: dict) -> None:
    print(f"[{project}] 技术栈: {', '.join(result['stacks'])}")
    for r in result["results"]:
        print(f"  - [{r['status']:8s}] {r['output']}")


def main(argv: list[str] | None = None) -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
        sys.stderr.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(description="agent-kit 同步器")
    parser.add_argument("--project", type=str, help="业务项目根路径")
    parser.add_argument("--all", action="store_true", help="同步 local/registry.json 中登记的所有项目")
    args = parser.parse_args(argv)

    config = load_config()

    if args.project:
        project = Path(args.project).expanduser().resolve()
        if not project.exists():
            print(f"错误：项目路径不存在 {project}", file=sys.stderr)
            return 1
        _print_summary(project, sync_project(project, config))
        return 0

    if args.all:
        projects = _load_registry()
        if not projects:
            print("local/registry.json 未登记任何项目")
            return 0
        for p in projects:
            project = Path(p)
            if project.exists():
                _print_summary(project, sync_project(project, config))
            else:
                print(f"跳过（不存在）：{p}")
        return 0

    parser.print_help()
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
