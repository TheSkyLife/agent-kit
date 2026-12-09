"""agent-kit MCP 服务：init_project / get_handoff / save_handoff / get_rules。"""
from __future__ import annotations

import sys
from datetime import datetime
from pathlib import Path

from mcp.server.mcpserver import MCPServer

AGENT_KIT = Path(__file__).resolve().parents[1]
SCRIPTS = AGENT_KIT / "scripts"
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

import sync as sync_mod  # noqa: E402

mcp = MCPServer("agent-kit")


def _state_dir(project: Path) -> Path:
    """交接状态目录：local/tracked 存项目内 .agent-state/；external 存配置的外部目录（按 project_id 分桶）。"""
    config = sync_mod.load_config()
    if config.get("state_sync") == "external" and config.get("external_state_dir"):
        root = Path(config["external_state_dir"]).expanduser().resolve()
        return root / sync_mod._project_id(project) / ".agent-state"
    return project / ".agent-state"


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


if __name__ == "__main__":
    mcp.run()
