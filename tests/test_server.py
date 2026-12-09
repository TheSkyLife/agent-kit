"""server.py 工具函数单元测试。"""
from __future__ import annotations

import sys
from pathlib import Path

AGENT_KIT = Path(__file__).resolve().parents[1]
SCRIPTS = AGENT_KIT / "scripts"
MCP_SERVER = AGENT_KIT / "mcp_server"
for p in (SCRIPTS, MCP_SERVER):
    if str(p) not in sys.path:
        sys.path.insert(0, str(p))

import server


def test_save_and_get_handoff_roundtrip(tmp_path: Path) -> None:
    proj = tmp_path / "proj"
    proj.mkdir()
    out = server.save_handoff(str(proj), handoff="交接内容", decisions="决策一", spec="规格一")
    assert "HANDOFF.md" in out
    got = server.get_handoff(str(proj))
    assert "交接内容" in got
    assert "决策一" in got
    assert "规格一" in got


def test_decisions_append_not_overwrite(tmp_path: Path) -> None:
    proj = tmp_path / "proj"
    proj.mkdir()
    server.save_handoff(str(proj), decisions="第一条决策")
    server.save_handoff(str(proj), decisions="第二条决策")
    content = (proj / ".agent-state" / "DECISIONS.md").read_text(encoding="utf-8")
    assert "第一条决策" in content
    assert "第二条决策" in content
    assert "---" in content  # 追加分隔符存在


def test_get_rules_bidirectional_match() -> None:
    r = server.get_rules("fastapi")
    assert "python-backend" in r
    r2 = server.get_rules("交接")
    assert "implicit-protocol" in r2


def test_get_rules_miss_returns_index() -> None:
    r = server.get_rules("不存在的主题xyz")
    assert "agent-kit 规则索引" in r


def test_get_rules_empty_topic_returns_index() -> None:
    r = server.get_rules("")
    assert "规则索引" in r  # 返回索引
    assert "=====" not in r  # 空串不吐规则正文（无正文分隔符）


def test_get_rules_short_topic_no_reverse_match() -> None:
    r = server.get_rules("s")
    assert "agent-kit 规则索引" in r  # 单字符不触发反向全量匹配


def test_get_rules_pack_includes_golden() -> None:
    r = server.get_rules("fastapi")
    assert "golden" in r  # 命中 pack 附带黄金样本路径


def test_state_dir_external_no_colon_roundtrip(tmp_path: Path, monkeypatch) -> None:
    proj = tmp_path / "proj"
    proj.mkdir()
    ext = tmp_path / "ext"
    cfg = server.sync_mod.load_config()
    cfg["state_sync"] = "external"
    cfg["external_state_dir"] = str(ext)
    monkeypatch.setattr(server.sync_mod, "load_config", lambda: cfg)
    # 无 remote 项目 → project_id 为 local_xxx（无冒号），external 建目录不应 OSError [WinError 123]
    out = server.save_handoff(str(proj), handoff="跨机交接", spec="跨机规格")
    assert "HANDOFF.md" in out
    got = server.get_handoff(str(proj))
    assert "跨机交接" in got
    assert "跨机规格" in got
    assert not (proj / ".agent-state").exists()  # external 不落项目内
    assert len(list(ext.glob("local_*/.agent-state"))) == 1


def test_get_rules_include_golden_inlines_content() -> None:
    r = server.get_rules("fastapi", include_golden=True)
    assert "===== packs/python-backend/golden/" in r  # 内联段落（含正文）
    r2 = server.get_rules("fastapi", include_golden=False)
    assert "（黄金样本" in r2
    assert "===== packs/python-backend/golden/" not in r2  # 不内联时仅路径提示


def test_init_project_refuses_missing_dir(tmp_path: Path) -> None:
    missing = tmp_path / "does-not-exist"
    r = server.init_project(str(missing))
    assert "不存在" in r
    assert not missing.exists()  # 未乱建目录


def test_init_project_create_if_missing(tmp_path: Path, monkeypatch) -> None:
    proj = tmp_path / "new-proj"
    monkeypatch.setattr(server.sync_mod, "register_project", lambda p: None)
    monkeypatch.setattr(server.sync_mod, "sync_project", lambda p, c: {"stacks": [], "results": []})
    r = server.init_project(str(proj), create_if_missing=True)
    assert proj.exists()
    assert "已接入" in r
