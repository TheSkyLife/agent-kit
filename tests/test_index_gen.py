"""index_gen.py 单元测试。"""
from __future__ import annotations

import sys
from pathlib import Path

AGENT_KIT = Path(__file__).resolve().parents[1]
SCRIPTS = AGENT_KIT / "scripts"
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

import index_gen


def test_refresh_lists_core_and_packs() -> None:
    text = index_gen.refresh()
    assert "core/implicit-protocol.md" in text
    assert "core/workflow.md" in text
    assert "packs/python-backend/rules.md" in text
    assert "packs/web-frontend/rules.md" in text


def test_refresh_preserves_keywords() -> None:
    text = index_gen.refresh()
    assert "fastapi" in text  # 关键字从现有 INDEX.md 保留


def test_load_keywords_uses_nested_pack_paths() -> None:
    mapping = index_gen._load_keywords(index_gen.INDEX.read_text(encoding="utf-8"))
    assert "packs/python-backend/rules.md" in mapping
