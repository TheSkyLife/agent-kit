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


@mcp.tool()
def init_project(project_path: str) -> str:
    """把空白业务项目接入 agent-kit：识别技术栈，生成四端配置与隐式交接目录。"""
    project = Path(project_path).expanduser().resolve()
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
    state = project / ".agent-state"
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
    state = project / ".agent-state"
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
def get_rules(topic: str) -> str:
    """按关键词拉取规则正文（core/ 或 packs/），未命中返回索引；关键词双向匹配。"""
    index = sync_mod.AGENT_KIT / "INDEX.md"
    if not index.exists():
        return "（INDEX.md 不存在）"
    mapping = sync_mod.parse_index(index)
    t = topic.lower()
    matched = []
    for keywords, path in mapping:
        if any(k.lower() in t or t in k.lower() for k in keywords):
            matched.append(path)
    seen: set[str] = set()
    matched = [p for p in matched if not (p in seen or seen.add(p))]
    if not matched:
        return sync_mod.read_index_help(index)
    out = []
    for rel in matched:
        f = sync_mod.AGENT_KIT / rel
        if f.exists():
            out.append(f"===== {rel} =====\n{f.read_text(encoding='utf-8')}")
    return "\n\n".join(out)


if __name__ == "__main__":
    mcp.run()
