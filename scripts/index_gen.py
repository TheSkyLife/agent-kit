"""刷新 INDEX.md：保证 core/ 与 packs/ 的文件都被索引，保留已有关键词。"""
from __future__ import annotations

import re
import sys
from pathlib import Path

AGENT_KIT = Path(__file__).resolve().parents[1]
INDEX = AGENT_KIT / "INDEX.md"

CORE_HEADER = "## core（通用规则，所有技术栈适用）"
PACK_HEADER = "## packs（技术栈规则包）"


def _first_heading(text: str) -> str:
    for line in text.splitlines():
        s = line.strip()
        if s.startswith("# "):
            return s[2:].strip()
    return ""


def _load_keywords(text: str) -> dict[str, str]:
    mapping = {}
    for line in text.splitlines():
        m = re.match(r"\|\s*(.+?)\s*\|\s*((?:core|packs)/[^\s|]+)\s*\|", line)
        if m:
            mapping[m.group(2)] = m.group(1).strip()
    return mapping


def _table(header: str, files: list[str], keywords: dict[str, str]) -> str:
    rows = [header, "", "| 关键词 | 文件 | 说明 |", "|--------|------|------|"]
    for rel in sorted(files):
        kw = keywords.get(rel, "待填")
        title = _first_heading((AGENT_KIT / rel).read_text(encoding="utf-8"))
        rows.append(f"| {kw} | {rel} | {title} |")
    return "\n".join(rows)


def refresh() -> str:
    keywords = _load_keywords(INDEX.read_text(encoding="utf-8")) if INDEX.exists() else {}
    core_files = [f"core/{f.name}" for f in sorted((AGENT_KIT / "core").glob("*.md"))]
    pack_files = [f"packs/{f.parent.name}/{f.name}" for f in sorted((AGENT_KIT / "packs").glob("*/rules.md"))]
    return (
        "# agent-kit 规则索引\n\n"
        "`get_rules` 按关键词在此索引中路由，再按需拉取正文。索引保持轻量。\n\n"
        + _table(CORE_HEADER, core_files, keywords)
        + "\n\n"
        + _table(PACK_HEADER, pack_files, keywords)
        + "\n"
    )


def main() -> None:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
        sys.stderr.reconfigure(encoding="utf-8")
    INDEX.write_text(refresh(), encoding="utf-8", newline="\n")
    print(f"INDEX.md 已刷新（{INDEX}）")


if __name__ == "__main__":
    main()
