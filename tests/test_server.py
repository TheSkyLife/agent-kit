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


# === Phase 2：run_on_linux / record_lesson / doctor_check ===

def test_run_on_linux_rejects_empty() -> None:
    assert "为空" in server.run_on_linux("")


def test_run_on_linux_rejects_dangerous() -> None:
    assert "高危" in server.run_on_linux("rm -rf /")


def test_run_on_linux_unknown_target() -> None:
    assert "未知 target" in server.run_on_linux("echo hi", target="bogus")


def test_run_on_linux_ssh_foo_not_ssh() -> None:
    # startswith("ssh") 宽松匹配已修：ssh_foo 应判为未知 target 而非 ssh 分支
    assert "未知 target" in server.run_on_linux("echo hi", target="ssh_foo")


def test_run_on_linux_ssh_preserves_alias_case(monkeypatch) -> None:
    captured: dict[str, list[str]] = {}

    def fake_run(args, **kwargs):
        captured["args"] = args
        class R:
            returncode = 0
            stdout = "ok"
            stderr = ""
        return R()

    monkeypatch.setattr(server.subprocess, "run", fake_run)
    r = server.run_on_linux("echo hi", target="ssh:Prod-Server")
    assert "Prod-Server" in captured["args"]  # 别名保留大小写（不整体 lower）
    assert "BatchMode=yes" in captured["args"]
    assert "ConnectTimeout=10" in captured["args"]
    assert "ok" in r


def test_is_dangerous_rm_root_only() -> None:
    assert server._is_dangerous("rm -rf /") is not None
    assert server._is_dangerous("rm -rf /tmp") is None  # 非根目录不拦截
    assert server._is_dangerous("echo hello") is None


def test_condense_log_keeps_error_and_tail() -> None:
    raw = "line1\nline2\nTraceback (most recent call last):\nline3\nline4"
    out = server._condense_log(raw)
    assert "Traceback" in out
    assert "line4" in out


def test_condense_log_empty() -> None:
    assert "无输出" in server._condense_log("")


def test_map_command_for_wsl() -> None:
    out = server._map_command_for_wsl("pytest D:" + "\\" + "work" + "\\" + "app")
    assert "/mnt/d/work/app" in out


def test_record_lesson_refuses_leak() -> None:
    r = server.record_lesson("token=" + "abcdefgh12345678", "python-backend")
    assert "敏感" in r


def test_record_lesson_unknown_scope() -> None:
    r = server.record_lesson("记住一个坑", "nonexistent-scope")
    assert "未知 scope" in r


def test_record_lesson_scope_traversal_rejected() -> None:
    r = server.record_lesson("记住一个坑", "../etc")
    assert "未知 scope" in r


def test_record_lesson_scope_implicit_protocol_rejected() -> None:
    r = server.record_lesson("记住一个坑", "implicit-protocol")
    assert "未知 scope" in r


def test_list_lesson_scopes_excludes_implicit_protocol() -> None:
    assert "implicit-protocol" not in server._list_lesson_scopes()


def test_append_lesson_creates_section(tmp_path: Path) -> None:
    f = tmp_path / "rules.md"
    f.write_text("# 规则\n\n## 正文\n\n内容\n", encoding="utf-8")
    server._append_lesson(f, "不要用 asyncio 在同步函数里")
    text = f.read_text(encoding="utf-8")
    assert "## 经验教训" in text
    assert "asyncio" in text
    assert "## 正文" in text  # 原内容保留


def test_append_lesson_appends_to_existing(tmp_path: Path) -> None:
    f = tmp_path / "rules.md"
    f.write_text("# 规则\n\n## 经验教训\n\n- [2026-01-01] 旧坑\n", encoding="utf-8")
    server._append_lesson(f, "新坑")
    text = f.read_text(encoding="utf-8")
    assert "旧坑" in text
    assert "新坑" in text


def test_record_lesson_full_flow(tmp_path: Path, monkeypatch) -> None:
    target = tmp_path / "lesson.md"
    target.write_text("# 标题\n\n正文\n", encoding="utf-8")
    monkeypatch.setattr(server, "_resolve_lesson_target", lambda scope: target)
    idx = tmp_path / "INDEX.md"
    monkeypatch.setattr(server.index_gen, "INDEX", idx)
    monkeypatch.setattr(server.index_gen, "refresh", lambda: "# idx")

    calls: list[str] = []

    def fake_run(cmd, **kwargs):
        calls.append(" ".join(cmd))
        class R:
            returncode = 0
            stdout = ""
            stderr = ""
        return R()

    monkeypatch.setattr(server.subprocess, "run", fake_run)
    r = server.record_lesson("记住这个坑：X", "python-backend")
    assert "已沉淀" in r
    assert "X" in target.read_text(encoding="utf-8")
    assert idx.read_text(encoding="utf-8") == "# idx"
    joined = " ".join(calls)
    assert "add" in joined
    assert "commit" in joined
    assert "--only" in joined  # 只提交规则文件与索引，不带用户暂存的无关改动


def test_doctor_check_returns_report() -> None:
    r = server.doctor_check()
    assert "环境检查" in r


# === external 状态目录：自动 git pull / push（FR-8）===


def test_external_state_root_none_by_default(monkeypatch) -> None:
    monkeypatch.setattr(server.sync_mod, "load_config", lambda: {"state_sync": "local"})
    assert server._external_state_root() is None


def test_external_state_root_returns_configured(tmp_path: Path, monkeypatch) -> None:
    ext = tmp_path / "ext"
    monkeypatch.setattr(
        server.sync_mod, "load_config", lambda: {"state_sync": "external", "external_state_dir": str(ext)}
    )
    assert server._external_state_root() == ext.resolve()


def test_get_handoff_pulls_external(tmp_path: Path, monkeypatch) -> None:
    proj = tmp_path / "proj"
    proj.mkdir()
    ext = tmp_path / "ext"
    (ext / ".git").mkdir(parents=True)
    monkeypatch.setattr(
        server.sync_mod, "load_config", lambda: {"state_sync": "external", "external_state_dir": str(ext)}
    )

    class R:
        returncode = 0
        stdout = ""
        stderr = ""

    calls: list[list[str]] = []
    monkeypatch.setattr(server.subprocess, "run", lambda args, **kw: (calls.append(list(args)) or R()))
    server.get_handoff(str(proj))
    assert any("pull" in " ".join(c) for c in calls)


def test_push_external_state_runs_git_sequence(tmp_path: Path, monkeypatch) -> None:
    ext = tmp_path / "ext"
    (ext / ".git").mkdir(parents=True)
    calls: list[list[str]] = []
    monkeypatch.setattr(server.subprocess, "run", lambda args, **kw: (calls.append(list(args)) or None))

    class _SyncThread:
        def __init__(self, target, daemon=False):
            self._target = target

        def start(self):
            self._target()

    monkeypatch.setattr(server.threading, "Thread", _SyncThread)
    server._push_external_state(ext, "local_abc")
    joined = [" ".join(c) for c in calls]
    assert any("add" in c for c in joined)
    assert any("commit" in c for c in joined)
    assert any("push" in c for c in joined)
    assert any("local_abc/.agent-state" in c for c in joined)
    assert any("--only" in c for c in joined)  # commit --only：不连带用户暂存的其他改动


def test_push_external_state_skips_without_git(tmp_path: Path, monkeypatch) -> None:
    ext = tmp_path / "ext"  # 无 .git
    calls: list[list[str]] = []
    monkeypatch.setattr(server.subprocess, "run", lambda args, **kw: (calls.append(list(args)) or None))
    server._push_external_state(ext, "local_abc")
    assert calls == []


def test_save_handoff_pushes_external(tmp_path: Path, monkeypatch) -> None:
    proj = tmp_path / "proj"
    proj.mkdir()
    ext = tmp_path / "ext"
    monkeypatch.setattr(
        server.sync_mod, "load_config", lambda: {"state_sync": "external", "external_state_dir": str(ext)}
    )
    pushed: list[tuple[Path, str]] = []
    monkeypatch.setattr(server, "_push_external_state", lambda root, pid: pushed.append((root, pid)))
    server.save_handoff(str(proj), handoff="跨机")
    assert len(pushed) == 1
    assert pushed[0][0] == ext.resolve()
    assert pushed[0][1].startswith("local_")


def test_pull_external_state_catches_oserror(tmp_path: Path, monkeypatch) -> None:
    ext = tmp_path / "ext"
    (ext / ".git").mkdir(parents=True)

    def _boom(*a, **k):
        raise OSError("git not found")

    monkeypatch.setattr(server.subprocess, "run", _boom)
    server._pull_external_state(ext)  # 不应抛异常


def test_push_external_state_catches_oserror(tmp_path: Path, monkeypatch) -> None:
    ext = tmp_path / "ext"
    (ext / ".git").mkdir(parents=True)

    def _boom(*a, **k):
        raise OSError("git not found")

    monkeypatch.setattr(server.subprocess, "run", _boom)

    class _SyncThread:
        def __init__(self, target, daemon=False):
            self._target = target

        def start(self):
            self._target()

    monkeypatch.setattr(server.threading, "Thread", _SyncThread)
    server._push_external_state(ext, "local_abc")  # 不应抛异常
