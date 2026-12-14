"""sync.py 单元测试。"""
from __future__ import annotations

import sys
from pathlib import Path

AGENT_KIT = Path(__file__).resolve().parents[1]
SCRIPTS = AGENT_KIT / "scripts"
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

import sync  # noqa: E402


def test_detect_stacks_python(tmp_path: Path) -> None:
    (tmp_path / "pyproject.toml").write_text("[project]\nname='demo'\n", encoding="utf-8")
    assert "python" in sync.detect_stacks(tmp_path)


def test_detect_stacks_empty(tmp_path: Path) -> None:
    assert sync.detect_stacks(tmp_path) == []


def test_load_config_has_expected_keys() -> None:
    config = sync.load_config()
    assert "core_files" in config
    assert "rule_files" in config
    assert "adapters" in config
    assert config["adapters"]["common"]["output"] == "AGENTS.md"


def test_collect_topic_files_pack_dest_name() -> None:
    config = sync.load_config()
    items = sync.collect_topic_files(config, ["python"])
    dest_names = {dest for _, dest in items}
    assert "workflow.md" in dest_names
    assert "python-backend.md" in dest_names  # pack 目标名取自父目录


def test_write_guarded_conflict(tmp_path: Path) -> None:
    project = tmp_path
    out = project / "AGENTS.md"
    manifest: dict = {"files": {}}
    assert sync._write_guarded(out, "v1", manifest, project)["status"] == "written"
    out.write_text("hand edited", encoding="utf-8")  # 模拟外部改动
    assert sync._write_guarded(out, "v2", manifest, project)["status"] == "conflict"
    assert (project / "AGENTS.md.conflict").exists()
    assert (project / "AGENTS.md.pending").exists()
    assert out.read_text(encoding="utf-8") == "hand edited"  # 未被覆盖


def test_sync_project_generates(tmp_path: Path) -> None:
    (tmp_path / "pyproject.toml").write_text("[project]\nname='demo'\n", encoding="utf-8")
    config = sync.load_config()
    result = sync.sync_project(tmp_path, config)
    assert (tmp_path / "AGENTS.md").exists()
    assert (tmp_path / "CLAUDE.md").exists()
    assert (tmp_path / ".claude" / "rules" / "workflow.md").exists()
    assert (tmp_path / ".claude" / "rules" / "python-backend.md").exists()
    assert (tmp_path / ".agents" / "rules" / "workflow.md").exists()
    assert (tmp_path / ".agents" / "rules" / "python-backend.md").exists()
    assert (tmp_path / ".codebuddy" / "rules" / "routing.md").exists()
    assert ".agent-state/" in (tmp_path / ".gitignore").read_text(encoding="utf-8")
    assert "eol=lf" in (tmp_path / ".gitattributes").read_text(encoding="utf-8")
    assert result["stacks"] == ["python"]


def test_ensure_gitattributes_created(tmp_path: Path) -> None:
    sync._ensure_gitattributes(tmp_path)
    assert "eol=lf" in (tmp_path / ".gitattributes").read_text(encoding="utf-8")


def test_ensure_gitattributes_respects_existing(tmp_path: Path) -> None:
    (tmp_path / ".gitattributes").write_text("# custom\n", encoding="utf-8")
    sync._ensure_gitattributes(tmp_path)
    assert (tmp_path / ".gitattributes").read_text(encoding="utf-8") == "# custom\n"


def test_write_guarded_unchanged_when_identical(tmp_path: Path) -> None:
    # 机器 B 拉取后本机无 manifest，但文件内容与待写入一致：应补录 manifest 而不报冲突
    project = tmp_path
    out = project / "AGENTS.md"
    out.write_text("same content", encoding="utf-8")
    manifest: dict = {"files": {}}
    r = sync._write_guarded(out, "same content", manifest, project)
    assert r["status"] == "unchanged"
    assert not (project / "AGENTS.md.conflict").exists()
    assert not (project / "AGENTS.md.pending").exists()
    assert manifest["files"]["AGENTS.md"]["sha256"] == sync._sha256("same content")


def test_ensure_gitignore_tracked_state(tmp_path: Path) -> None:
    config = sync.load_config()
    config["state_sync"] = "tracked"
    sync._ensure_gitignore(tmp_path, config)
    text = (tmp_path / ".gitignore").read_text(encoding="utf-8")
    assert ".agent-kit/" in text
    assert ".agent-state/" not in text  # tracked 模式不隔离交接状态


def test_ensure_gitignore_cleans_old_comment_and_idempotent(tmp_path: Path) -> None:
    # 旧版曾留下孤儿注释，须被清理且不累积；重复运行幂等
    (tmp_path / ".gitignore").write_text(
        "# Python\n__pycache__/\n\n# agent-kit 生成的同步产物（不入库）\n.agent-state/\n.agent-kit/\n",
        encoding="utf-8",
    )
    config = sync.load_config()
    sync._ensure_gitignore(tmp_path, config)
    text = (tmp_path / ".gitignore").read_text(encoding="utf-8")
    assert "# agent-kit 生成的同步产物（不入库）" not in text
    assert text.count("# agent-kit 生成") == 1
    assert text.count(".agent-kit/") == 1
    assert text.count(".agent-state/") == 1
    before = text
    sync._ensure_gitignore(tmp_path, config)
    assert (tmp_path / ".gitignore").read_text(encoding="utf-8") == before


def test_detect_stacks_data_not_bare_dir(tmp_path: Path) -> None:
    (tmp_path / "data").mkdir()
    assert "data" not in sync.detect_stacks(tmp_path)  # 裸 data/ 目录不误判


def test_detect_stacks_data_notebooks(tmp_path: Path) -> None:
    (tmp_path / "notebooks").mkdir()
    assert "data" in sync.detect_stacks(tmp_path)


def test_register_project_migrates_old_format(tmp_path: Path, monkeypatch) -> None:
    import json
    reg = tmp_path / "registry.json"
    old_proj = tmp_path / "old"
    old_proj.mkdir()
    reg.write_text(json.dumps({"projects": [str(old_proj)]}), encoding="utf-8")
    monkeypatch.setattr(sync, "LOCAL_REGISTRY", reg)
    proj = tmp_path / "proj"
    proj.mkdir()
    sync.register_project(proj)
    data = json.loads(reg.read_text(encoding="utf-8"))
    assert all(isinstance(p, dict) and "id" in p and "path" in p for p in data["projects"])
    assert any(p["path"] == str(old_proj) for p in data["projects"])  # 旧路径保留并升级


def test_project_id_local_has_no_colon(tmp_path: Path) -> None:
    # Windows NTFS 不允许冒号，external 模式按 project_id 建目录不能含 ':'
    pid = sync._project_id(tmp_path)
    assert ":" not in pid
    assert pid.startswith("local_")


def test_sync_project_external_skips_state_dir(tmp_path: Path) -> None:
    (tmp_path / "pyproject.toml").write_text("[project]\nname='demo'\n", encoding="utf-8")
    config = sync.load_config()
    config["state_sync"] = "external"
    config["external_state_dir"] = str(tmp_path / "ext")
    sync.sync_project(tmp_path, config)
    assert not (tmp_path / ".agent-state").exists()  # external 模式不建项目内空状态目录


def test_prune_registry_removes_missing(tmp_path: Path, monkeypatch) -> None:
    import json
    existing = tmp_path / "existing"
    existing.mkdir()
    missing = tmp_path / "missing"
    reg = tmp_path / "registry.json"
    reg.write_text(json.dumps({"projects": [
        {"id": "local_aaa", "path": str(existing)},
        {"id": "local_bbb", "path": str(missing)},
    ]}), encoding="utf-8")
    monkeypatch.setattr(sync, "LOCAL_REGISTRY", reg)
    assert sync.prune_registry() == 0
    data = json.loads(reg.read_text(encoding="utf-8"))
    assert [p["path"] for p in data["projects"]] == [str(existing)]


def test_prune_registry_normalizes_colon_id(tmp_path: Path, monkeypatch) -> None:
    import json
    proj = tmp_path / "proj"
    proj.mkdir()
    reg = tmp_path / "registry.json"
    reg.write_text(json.dumps({"projects": [{"id": "local:abc123", "path": str(proj)}]}), encoding="utf-8")
    monkeypatch.setattr(sync, "LOCAL_REGISTRY", reg)
    sync.prune_registry()
    data = json.loads(reg.read_text(encoding="utf-8"))
    assert data["projects"][0]["id"] == "local_abc123"
    assert ":" not in data["projects"][0]["id"]


def test_estimate_tokens() -> None:
    assert sync._estimate_tokens("") == 0
    assert sync._estimate_tokens("abcd") == 1
    assert sync._estimate_tokens("abcdefgh") == 2


def test_check_entry_budget_over_lines(capsys) -> None:
    warn = sync._check_entry_budget("AGENTS.md", "line\n" * 151, 150, 4000, True)
    assert warn["over"] is True
    assert warn["lines"] > 150
    assert "行数" in warn["issues"][0]
    assert "[预算预警]" in capsys.readouterr().err


def test_check_entry_budget_over_tokens(capsys) -> None:
    warn = sync._check_entry_budget("AGENTS.md", "x" * 20000, 150, 4000, True)
    assert warn["over"] is True
    assert warn["tokens"] == 5000
    assert "估算 token" in warn["issues"][0]
    assert "[预算预警]" in capsys.readouterr().err


def test_check_entry_budget_within(capsys) -> None:
    warn = sync._check_entry_budget("AGENTS.md", "short\n" * 5, 150, 4000, True)
    assert warn["over"] is False
    assert warn["issues"] == []
    assert capsys.readouterr().err == ""


def test_check_entry_budget_warn_disabled(capsys) -> None:
    warn = sync._check_entry_budget("AGENTS.md", "x" * 20000, 150, 4000, False)
    assert warn["over"] is True
    assert capsys.readouterr().err == ""


def test_sync_project_budget_warning_manifest(tmp_path, monkeypatch, capsys) -> None:
    (tmp_path / "pyproject.toml").write_text("[project]\nname='demo'\n", encoding="utf-8")
    config = sync.load_config()
    monkeypatch.setattr(sync, "build_rules_text", lambda _files: "line\n" * 151)
    sync.sync_project(tmp_path, config)
    assert "[预算预警]" in capsys.readouterr().err
    manifest = sync._load_manifest(tmp_path / ".agent-kit" / "manifest.json")
    assert "budget_warnings" in manifest
    assert all(w["over"] for w in manifest["budget_warnings"])


def test_hook_templates_exist_with_placeholder() -> None:
    for name in ("session-start", "pre-compact"):
        p = sync.AGENT_KIT / "hooks" / name
        assert p.exists()
        assert "__AGENT_KIT__" in p.read_text(encoding="utf-8")


def test_main_over_limit_exit_code_zero(tmp_path, monkeypatch, capsys) -> None:
    # 常驻入口超预算时仅预警，退出码仍 0（非致命）
    (tmp_path / "pyproject.toml").write_text("[project]\nname='demo'\n", encoding="utf-8")
    monkeypatch.setattr(sync, "build_rules_text", lambda _files: "line\n" * 151)
    assert sync.main(["--project", str(tmp_path)]) == 0
    assert "[预算预警]" in capsys.readouterr().err


def test_main_no_warn_token_budget(tmp_path, monkeypatch, capsys) -> None:
    (tmp_path / "pyproject.toml").write_text("[project]\nname='demo'\n", encoding="utf-8")
    monkeypatch.setattr(sync, "build_rules_text", lambda _files: "line\n" * 151)
    assert sync.main(["--project", str(tmp_path), "--no-warn-token-budget"]) == 0
    assert "[预算预警]" not in capsys.readouterr().err


def test_main_max_entry_tokens_override(tmp_path, monkeypatch, capsys) -> None:
    # --max-entry-tokens 调低阈值后，未超行数但超 token 即触发预警
    (tmp_path / "pyproject.toml").write_text("[project]\nname='demo'\n", encoding="utf-8")
    monkeypatch.setattr(sync, "build_rules_text", lambda _files: "short\n" * 5)
    assert sync.main(["--project", str(tmp_path), "--max-entry-tokens", "5"]) == 0
    assert "[预算预警]" in capsys.readouterr().err


def test_sync_project_budget_recovery_removes_warning(tmp_path, monkeypatch) -> None:
    # 超限时写入 budget_warnings；预算恢复后旧预警被清除
    (tmp_path / "pyproject.toml").write_text("[project]\nname='demo'\n", encoding="utf-8")
    config = sync.load_config()
    manifest_file = tmp_path / ".agent-kit" / "manifest.json"
    monkeypatch.setattr(sync, "build_rules_text", lambda _files: "line\n" * 151)
    sync.sync_project(tmp_path, config)
    assert "budget_warnings" in sync._load_manifest(manifest_file)
    monkeypatch.setattr(sync, "build_rules_text", lambda _files: "ok\n")
    sync.sync_project(tmp_path, config)
    assert "budget_warnings" not in sync._load_manifest(manifest_file)
