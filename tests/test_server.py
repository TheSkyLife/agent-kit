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


# === P0：多 Agent 盲审、视角隔离与轮次熔断 ===


def test_handoff_append_by_task_and_archive(tmp_path: Path) -> None:
    proj = tmp_path / "proj"
    proj.mkdir()
    server.save_handoff(str(proj), handoff="步骤一", author="codex", task_id="T1", phase="implementing")
    server.save_handoff(str(proj), handoff="步骤二", author="claude", task_id="T1", phase="implementing")
    raw = (proj / ".agent-state" / "HANDOFF.md").read_text(encoding="utf-8")
    assert "[task:T1] [codex]" in raw and "步骤一" in raw
    assert "[task:T1] [claude]" in raw and "步骤二" in raw

    # 切换到新 task_id 自动归档旧 HANDOFF.md
    out = server.save_handoff(str(proj), handoff="新任务内容", author="codex", task_id="T2", phase="implementing")
    assert "归档" in out
    assert (proj / ".agent-state" / "archive" / "HANDOFF-T1.md").exists()
    raw2 = (proj / ".agent-state" / "HANDOFF.md").read_text(encoding="utf-8")
    assert "步骤一" not in raw2
    assert "新任务内容" in raw2


def test_blind_review_hides_handoff_from_reviewer(tmp_path: Path) -> None:
    proj = tmp_path / "proj"
    proj.mkdir()
    out = server.save_handoff(
        str(proj),
        spec="必须通过验收标准 A",
        decisions="暂不做缓存",
        handoff="这是实施者内部吐槽，盲审者不可见",
        author="codex",
        task_id="T1",
        phase="ready_for_review",
    )
    assert "证据核验[missing]" in out

    # role="auto" 在 ready_for_review 下自动切换为 reviewer，物理屏蔽 HANDOFF.md
    review_view = server.get_handoff(str(proj), role="auto")
    assert "盲审视角" in review_view
    assert "必须通过验收标准 A" in review_view
    assert "暂不做缓存" in review_view
    assert "实施者内部吐槽" not in review_view
    assert "===== HANDOFF.md =====" not in review_view

    # role="all" 可见全量
    all_view = server.get_handoff(str(proj), role="all")
    assert "实施者内部吐槽" in all_view


def _extract_review_version(view: str) -> str:
    import re

    m = re.search(r"review_version:\s*([0-9a-f]+)", view)
    assert m, f"review_version not found in view:\n{view}"
    return m.group(1)


def test_submit_review_validation_and_circuit_breaker(tmp_path: Path) -> None:
    proj = tmp_path / "proj"
    proj.mkdir()
    server.save_handoff(
        str(proj),
        spec="规格",
        handoff="实现完成",
        task_id="T-cb",
        phase="ready_for_review",
    )
    rv = _extract_review_version(server.get_handoff(str(proj), role="auto"))

    # 校验：有 Blocker 不能 approve；无 Blocker 不能 request_changes
    assert "错误" in server.submit_review(str(proj), verdict="approve", task_id="T-cb", review_version=rv, blockers=["漏了校验"])
    assert "错误" in server.submit_review(str(proj), verdict="request_changes", task_id="T-cb", review_version=rv, suggestions=["命名可优化"])

    # 第 1 轮打回 -> fixing
    r1 = server.submit_review(
        str(proj),
        verdict="request_changes",
        task_id="T-cb",
        review_version=rv,
        blockers=["缺少空值检查"],
        suggestions=["可提取辅助函数"],
        reviewer="workbuddy",
    )
    assert "fixing" in r1
    assert "1/2" in r1

    # fixer 视角可见 HANDOFF + REVIEW
    fixer_view = server.get_handoff(str(proj), role="auto")
    assert "修复视角" in fixer_view
    assert "缺少空值检查" in fixer_view
    assert "实现完成" in fixer_view

    # 第 2 轮仍打回 -> 触发 needs_human 熔断
    server.save_handoff(str(proj), handoff="已修", phase="ready_for_review")
    rv2 = _extract_review_version(server.get_handoff(str(proj), role="auto"))
    r2 = server.submit_review(str(proj), verdict="request_changes", task_id="T-cb", review_version=rv2, blockers=["边界条件仍失败"])
    assert "needs_human" in r2

    # 熔断态拒绝继续盲审，且普通阶段更新 / 切换任务不能绕过熔断
    r3 = server.submit_review(str(proj), verdict="approve", task_id="T-cb", review_version=rv2)
    assert "needs_human" in r3 and "错误" in r3
    assert "错误" in server.save_handoff(str(proj), phase="implementing")
    assert "错误" in server.save_handoff(str(proj), task_id="T-bypass", handoff="绕过")

    # 人类裁决解锁并重置轮次 + 采集有效证据后可正常 approve -> done
    server.collect_evidence(str(proj), checks=[f'"{sys.executable}" -c "print(1)"'])
    server.save_handoff(str(proj), phase="ready_for_review", reset_rounds=True)
    rv3 = _extract_review_version(server.get_handoff(str(proj), role="auto"))
    r4 = server.submit_review(str(proj), verdict="approve", task_id="T-cb", review_version=rv3, summary="符合规格")
    assert "done" in r4
    assert "1/2" in r4


def test_p1_01_save_handoff_cannot_directly_set_done(tmp_path: Path) -> None:
    proj = tmp_path / "proj"
    proj.mkdir()
    assert "不能直接设为 done" in server.save_handoff(str(proj), phase="done")
    assert "必须提供 reason" in server.save_handoff(str(proj), phase="closed_by_human")
    ok = server.save_handoff(str(proj), phase="closed_by_human", reason="需求取消")
    assert "STATE.json" in ok
    assert "closed_reason: 需求取消" in server.get_handoff(str(proj), role="all")


def test_p1_02_submit_review_full_object_binding(tmp_path: Path) -> None:
    proj = tmp_path / "proj"
    proj.mkdir()
    code = proj / "app.py"
    code.write_text("v = 1\n", encoding="utf-8")

    server.collect_evidence(str(proj), checks=[f'"{sys.executable}" -c "print(1)"'])
    server.save_handoff(str(proj), spec="规格v1", decisions="决策v1", handoff="v1", task_id="T1", phase="ready_for_review")
    rv1 = _extract_review_version(server.get_handoff(str(proj), role="auto"))

    # 1) 缺少或错误的 task_id 被拒绝，且不增加轮次、不改变阶段
    assert "必须提供非空的 task_id" in server.submit_review(str(proj), verdict="approve", review_version=rv1)
    assert "任务 ID 不匹配" in server.submit_review(str(proj), verdict="approve", task_id="WRONG", review_version=rv1)
    assert "必须提供非空的 review_version" in server.submit_review(str(proj), verdict="approve", task_id="T1")
    st_mid = server.state_store.load_state(proj / ".agent-state")
    assert st_mid["review_round"] == 0 and st_mid["phase"] == "ready_for_review"

    # 2) 修改 SPEC 后，旧结论被拒绝（代码未变、证据仍 valid），且不增加轮次/不改阶段
    server.save_handoff(str(proj), spec="规格v2")
    assert "审查版本不匹配" in server.submit_review(str(proj), verdict="approve", task_id="T1", review_version=rv1)
    st_mid2 = server.state_store.load_state(proj / ".agent-state")
    assert st_mid2["review_round"] == 0 and st_mid2["phase"] == "ready_for_review"

    # 3) 修改 DECISIONS 后，旧结论同样被拒绝
    rv2 = _extract_review_version(server.get_handoff(str(proj), role="auto"))
    assert rv2 != rv1
    server.save_handoff(str(proj), decisions="决策v2")
    assert "审查版本不匹配" in server.submit_review(str(proj), verdict="approve", task_id="T1", review_version=rv2)

    # 4) 切换任务但代码不变，旧结论被拒绝
    rv3 = _extract_review_version(server.get_handoff(str(proj), role="auto"))
    server.save_handoff(str(proj), task_id="T2", handoff="t2", phase="ready_for_review")
    server.collect_evidence(str(proj), checks=[f'"{sys.executable}" -c "print(1)"'])
    assert "审查版本不匹配" in server.submit_review(str(proj), verdict="approve", task_id="T2", review_version=rv3)

    # 5) 重新读取并完成审查后，可以正常提交
    rv_t2 = _extract_review_version(server.get_handoff(str(proj), role="auto"))
    ok = server.submit_review(str(proj), verdict="approve", task_id="T2", review_version=rv_t2)
    assert "done" in ok


def test_p1_01_submit_review_requires_ready_phase_and_fresh_evidence(tmp_path: Path) -> None:
    proj = tmp_path / "proj"
    proj.mkdir()
    code = proj / "app.py"
    code.write_text("a = 1\n", encoding="utf-8")

    # 未初始化项目不能直接提交审查
    assert "尚未初始化" in server.submit_review(str(proj), verdict="approve", task_id="T1", review_version="x")

    # implementing 阶段不能提交审查
    server.save_handoff(str(proj), handoff="开发中", task_id="T1", phase="implementing")
    assert "仅允许在 ready_for_review" in server.submit_review(str(proj), verdict="approve", task_id="T1", review_version="x")

    # 采集证据并提审 -> 修改代码 -> get_handoff 实时显示 stale，approve 被拒
    server.collect_evidence(str(proj), checks=[f'"{sys.executable}" -c "print(1)"'])
    server.save_handoff(str(proj), phase="ready_for_review")
    code.write_text("a = 2\n", encoding="utf-8")

    view = server.get_handoff(str(proj), role="auto")
    assert "evidence: stale" in view
    rv = _extract_review_version(view)
    res = server.submit_review(str(proj), verdict="approve", task_id="T1", review_version=rv)
    assert "错误" in res and "stale" in res

    # 重新采集证据后可正常 approve，且 REVIEW.md 绑定 task_id 与代码指纹
    server.collect_evidence(str(proj), checks=[f'"{sys.executable}" -c "print(1)"'])
    rv_fresh = _extract_review_version(server.get_handoff(str(proj), role="auto"))
    ok = server.submit_review(str(proj), verdict="approve", task_id="T1", review_version=rv_fresh, summary="通过")
    assert "done" in ok
    review_md = (proj / ".agent-state" / "REVIEW.md").read_text(encoding="utf-8")
    assert "task:T1" in review_md
    assert "fp:" in review_md


def test_new_task_resets_review_state_and_archives_review(tmp_path: Path) -> None:
    proj = tmp_path / "proj"
    proj.mkdir()
    server.save_handoff(str(proj), handoff="旧实现", task_id="T1", phase="ready_for_review")
    rv = _extract_review_version(server.get_handoff(str(proj), role="auto"))
    server.submit_review(str(proj), verdict="request_changes", task_id="T1", review_version=rv, blockers=["旧 Blocker"])
    assert (proj / ".agent-state" / "REVIEW.md").exists()

    # 切换新任务 T2：归档 HANDOFF + REVIEW，重置 review_round=0，不污染新任务
    out = server.save_handoff(str(proj), handoff="新实现", task_id="T2")
    assert "REVIEW-T1.md" in out
    assert not (proj / ".agent-state" / "REVIEW.md").exists()
    view = server.get_handoff(str(proj), role="auto")
    assert "旧 Blocker" not in view
    assert "review_round: 0/2" in view


def test_concurrent_subprocess_handoff_append_no_loss(tmp_path: Path) -> None:
    import subprocess

    proj = tmp_path / "proj"
    proj.mkdir()
    script = (
        f"import sys; sys.path.insert(0, {str(MCP_SERVER)!r}); sys.path.insert(0, {str(SCRIPTS)!r}); "
        f"import server; "
        f"server.save_handoff({str(proj)!r}, handoff='msg-' + sys.argv[1], author='p' + sys.argv[1], task_id='T1')"
    )
    procs = [subprocess.Popen([sys.executable, "-c", script, str(i)]) for i in range(4)]
    for p in procs:
        assert p.wait(timeout=30) == 0
    raw = (proj / ".agent-state" / "HANDOFF.md").read_text(encoding="utf-8")
    for i in range(4):
        assert f"msg-{i}" in raw


def test_review_request_id_isolates_rounds_even_with_unchanged_code(tmp_path: Path) -> None:
    import re

    proj = tmp_path / "proj"
    proj.mkdir()
    (proj / "app.py").write_text("x = 1\n", encoding="utf-8")

    server.collect_evidence(str(proj), checks=[f'"{sys.executable}" -c "print(1)"'])
    server.save_handoff(str(proj), spec="S1", handoff="h1", task_id="T1", phase="ready_for_review")
    v1 = server.get_handoff(str(proj), role="auto")
    req1 = re.search(r"review_request_id:\s*(\S+)", v1).group(1)
    rv1 = _extract_review_version(v1)

    # 已处于 ready_for_review 时的普通保存不更换 review_request_id
    server.save_handoff(str(proj), handoff="补充说明")
    v1_again = server.get_handoff(str(proj), role="auto")
    assert re.search(r"review_request_id:\s*(\S+)", v1_again).group(1) == req1

    # 第一轮打回 -> fixing（消费 req1）
    r1 = server.submit_review(
        str(proj), verdict="request_changes", task_id="T1", review_version=rv1, review_request_id=req1, blockers=["缺日志"]
    )
    assert "fixing" in r1

    # 即使代码和契约完全不变，重新提审生成新 req2
    server.save_handoff(str(proj), phase="ready_for_review")
    v2 = server.get_handoff(str(proj), role="auto")
    req2 = re.search(r"review_request_id:\s*(\S+)", v2).group(1)
    rv2 = _extract_review_version(v2)
    assert req2 != req1 and rv2 != rv1

    # 用上一轮旧结论提交必须被拒绝，且不改阶段、不增轮次
    rej = server.submit_review(str(proj), verdict="approve", task_id="T1", review_version=rv1, review_request_id=req1)
    assert "错误" in rej
    st = server.state_store.load_state(proj / ".agent-state")
    assert st["phase"] == "ready_for_review" and st["review_round"] == 1

    # 用新请求 ID 和新版本提交成功 -> done
    ok = server.submit_review(str(proj), verdict="approve", task_id="T1", review_version=rv2, review_request_id=req2)
    assert "done" in ok


def test_save_handoff_invalid_phase_and_role(tmp_path: Path) -> None:
    proj = tmp_path / "proj"
    proj.mkdir()
    assert "未知 phase" in server.save_handoff(str(proj), phase="bogus")
    assert "未知 role" in server.get_handoff(str(proj), role="bogus")


def test_collect_evidence_tool_and_ready_verify(tmp_path: Path) -> None:
    proj = tmp_path / "proj"
    proj.mkdir()
    out = server.collect_evidence(str(proj), checks=[f'"{sys.executable}" -c "print(123)"'])
    assert "[PASS]" in out
    assert (proj / ".agent-state" / "EVIDENCE.md").exists()
    assert (proj / ".agent-state" / "EVIDENCE.json").exists()
    ready_out = server.save_handoff(str(proj), phase="ready_for_review")
    assert "证据核验[valid]" in ready_out
