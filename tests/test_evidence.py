"""evidence.py 确定性机器证据采集与新鲜度核验单元测试。"""
from __future__ import annotations

import subprocess
import sys
from pathlib import Path

MCP_SERVER = Path(__file__).resolve().parents[1] / "mcp_server"
if str(MCP_SERVER) not in sys.path:
    sys.path.insert(0, str(MCP_SERVER))

import evidence  # noqa: E402


def test_collect_evidence_explicit_checks_and_meta(tmp_path: Path) -> None:
    proj = tmp_path / "proj"
    proj.mkdir()
    state = proj / ".agent-state"
    cmd_ok = f'"{sys.executable}" -c "print(\'hello-evidence\')"'
    cmd_fail = f'"{sys.executable}" -c "import sys; print(\'boom\'); sys.exit(2)"'

    content = evidence.collect_evidence(proj, state, checks=[cmd_ok, cmd_fail])
    assert "非 Git 仓库" in content
    assert "[PASS]" in content
    assert "hello-evidence" in content
    assert "[FAIL]" in content
    assert "退出码 2" in content
    assert (state / "EVIDENCE.md").exists()
    assert (state / "EVIDENCE.json").exists()

    status, _ = evidence.verify_evidence_freshness(proj, state)
    assert status == "failed"


def test_collect_evidence_missing_checks_marked_missing(tmp_path: Path) -> None:
    proj = tmp_path / "proj"
    proj.mkdir()
    state = proj / ".agent-state"
    content = evidence.collect_evidence(proj, state, checks=[])
    assert "missing" in content
    status, _ = evidence.verify_evidence_freshness(proj, state)
    assert status == "missing"


def test_collect_evidence_blocks_dangerous_command(tmp_path: Path) -> None:
    proj = tmp_path / "proj"
    proj.mkdir()
    state = proj / ".agent-state"

    content = evidence.collect_evidence(
        proj,
        state,
        checks=["rm -rf /"],
        is_dangerous_fn=lambda c: "危险命令" if "rm -rf /" in c else None,
    )
    assert "[BLOCKED]" in content
    assert "危险命令" in content


def test_collect_evidence_handles_timeout_as_timeout_status(tmp_path: Path, monkeypatch) -> None:
    proj = tmp_path / "proj"
    proj.mkdir()
    state = proj / ".agent-state"
    orig_popen = evidence.subprocess.Popen

    class _FakeProc:
        pid = 999999
        _handle = 0

        def communicate(self, timeout=None):
            raise subprocess.TimeoutExpired(cmd="slow", timeout=1)

        def poll(self):
            return None

        def kill(self):
            pass

    def _fake_popen(*a, **k):
        if k.get("shell"):
            return _FakeProc()
        return orig_popen(*a, **k)

    monkeypatch.setattr(evidence.subprocess, "Popen", _fake_popen)
    monkeypatch.setattr(evidence, "_create_windows_job_for_proc", lambda p: (None, ""))
    monkeypatch.setattr(
        evidence,
        "_terminate_process_tree",
        lambda p, job_handle=None: {"ok": True, "error": "", "cleanup_elapsed": 0.01},
    )
    content = evidence.collect_evidence(proj, state, checks=["echo slow"], timeout=1)
    assert "[TIMEOUT]" in content
    status, _ = evidence.verify_evidence_freshness(proj, state)
    assert status == "timeout"


def test_timeout_kills_child_process_tree_and_stops_file_writes(tmp_path: Path) -> None:
    import time

    proj = tmp_path / "proj"
    proj.mkdir()
    state = proj / ".agent-state"
    marker = proj / "child_writes.txt"
    child_py = tmp_path / "child.py"
    parent_py = tmp_path / "parent.py"
    child_py.write_text(
        f"import time\np = {str(marker)!r}\n"
        "for i in range(200):\n"
        "    with open(p, 'a', encoding='utf-8') as fh:\n"
        "        fh.write(f'{i}\\n')\n"
        "    time.sleep(0.05)\n",
        encoding="utf-8",
    )
    parent_py.write_text(
        f"import subprocess, sys\n"
        f"p = subprocess.Popen([sys.executable, {str(child_py)!r}])\n"
        "p.wait()\n",
        encoding="utf-8",
    )
    cmd = f'"{sys.executable}" "{parent_py}"'
    t0 = time.monotonic()
    content = evidence.collect_evidence(proj, state, checks=[cmd], timeout=1)
    elapsed = time.monotonic() - t0
    assert "[TIMEOUT]" in content
    assert "无法确认子进程已终止" not in content
    assert elapsed < 10.0  # 在合理清理余量内返回
    count_after = len(marker.read_text(encoding="utf-8").splitlines()) if marker.exists() else 0
    time.sleep(0.35)
    count_later = len(marker.read_text(encoding="utf-8").splitlines()) if marker.exists() else 0
    assert count_later == count_after  # 子进程已退出，不再继续写文件


def test_timeout_parent_exits_early_orphan_child_killed(tmp_path: Path) -> None:
    import time

    proj = tmp_path / "proj"
    proj.mkdir()
    state = proj / ".agent-state"
    marker = proj / "orphan_writes.txt"
    child_py = tmp_path / "orphan_child.py"
    parent_py = tmp_path / "early_parent.py"
    # 子进程继承 stdout 管道并持续写文件，父进程派生后立即退出（形成孤儿进程）
    child_py.write_text(
        f"import time\np = {str(marker)!r}\n"
        "for i in range(200):\n"
        "    with open(p, 'a', encoding='utf-8') as fh:\n"
        "        fh.write(f'{i}\\n')\n"
        "    time.sleep(0.05)\n",
        encoding="utf-8",
    )
    parent_py.write_text(
        f"import subprocess, sys\n"
        f"subprocess.Popen([sys.executable, {str(child_py)!r}])\n",
        encoding="utf-8",
    )
    cmd = f'"{sys.executable}" "{parent_py}"'
    content = evidence.collect_evidence(proj, state, checks=[cmd], timeout=1)
    assert "[TIMEOUT]" in content
    count_after = len(marker.read_text(encoding="utf-8").splitlines()) if marker.exists() else 0
    time.sleep(0.35)
    count_later = len(marker.read_text(encoding="utf-8").splitlines()) if marker.exists() else 0
    assert count_later == count_after  # 孤儿孙进程已被 Job Object / 进程组彻底回收


def test_timeout_cleanup_permission_denied_reports_failure(tmp_path: Path, monkeypatch) -> None:
    proj = tmp_path / "proj"
    proj.mkdir()
    state = proj / ".agent-state"
    orig_popen = evidence.subprocess.Popen
    orig_run = evidence.subprocess.run

    class _FakeProc:
        pid = 999999
        _handle = 0

        def communicate(self, timeout=None):
            if timeout == 1:
                raise subprocess.TimeoutExpired(cmd="slow", timeout=1)
            return ("", "")

        def poll(self):
            return None

    monkeypatch.setattr(evidence.subprocess, "Popen", lambda *a, **k: _FakeProc() if k.get("shell") else orig_popen(*a, **k))
    monkeypatch.setattr(evidence, "_create_windows_job_for_proc", lambda p: (None, ""))

    if sys.platform == "win32":
        class _Denied:
            returncode = 5
            stdout = ""
            stderr = "ERROR: Access is denied."

        monkeypatch.setattr(
            evidence.subprocess,
            "run",
            lambda args, **k: _Denied() if isinstance(args, list) and args and args[0] == "taskkill" else orig_run(args, **k),
        )
    else:
        monkeypatch.setattr(evidence.os, "killpg", lambda pid, sig: (_ for _ in ()).throw(PermissionError("denied")))

    content = evidence.collect_evidence(proj, state, checks=["echo slow"], timeout=1)
    assert "[TIMEOUT]" in content
    assert "无法确认子进程已终止" in content
    assert evidence.verify_evidence_freshness(proj, state, write_missing_stub=False)[0] == "timeout"


def test_timeout_cleanup_command_timeout_reports_failure(tmp_path: Path, monkeypatch) -> None:
    proj = tmp_path / "proj"
    proj.mkdir()
    state = proj / ".agent-state"
    orig_popen = evidence.subprocess.Popen
    orig_run = evidence.subprocess.run

    class _FakeProc:
        pid = 999999
        _handle = 0

        def communicate(self, timeout=None):
            raise subprocess.TimeoutExpired(cmd="slow", timeout=timeout or 1)

        def poll(self):
            return None

    monkeypatch.setattr(evidence.subprocess, "Popen", lambda *a, **k: _FakeProc() if k.get("shell") else orig_popen(*a, **k))
    monkeypatch.setattr(evidence, "_create_windows_job_for_proc", lambda p: (None, ""))

    if sys.platform == "win32":
        def _tk_timeout(args, **k):
            if isinstance(args, list) and args and args[0] == "taskkill":
                raise subprocess.TimeoutExpired(cmd="taskkill", timeout=10)
            return orig_run(args, **k)

        monkeypatch.setattr(evidence.subprocess, "run", _tk_timeout)
    else:
        monkeypatch.setattr(evidence.os, "killpg", lambda pid, sig: None)

    content = evidence.collect_evidence(proj, state, checks=["echo slow"], timeout=1)
    assert "[TIMEOUT]" in content
    assert "无法确认子进程已终止" in content
    assert evidence.verify_evidence_freshness(proj, state, write_missing_stub=False)[0] == "timeout"


def test_job_handle_closed_exactly_once_across_paths(tmp_path: Path, monkeypatch) -> None:
    proj = tmp_path / "proj"
    proj.mkdir()
    closed: list[int] = []
    orig_close = evidence._close_windows_job
    monkeypatch.setattr(evidence, "_close_windows_job", lambda h: (closed.append(h), orig_close(h)))

    # 1) 正常退出：若绑定了句柄则恰好关闭一次
    res_ok = evidence._run_single_check(proj, f'"{sys.executable}" -c "print(1)"', timeout=10)
    assert res_ok["status"] == "PASS"
    if sys.platform == "win32":
        assert len(closed) == 1

    # 2) 超时退出：同样恰好关闭一次（_terminate_process_tree 不重复关闭）
    closed.clear()
    sleep_py = tmp_path / "s.py"
    sleep_py.write_text("import time\ntime.sleep(5)\n", encoding="utf-8")
    res_to = evidence._run_single_check(proj, f'"{sys.executable}" "{sleep_py}"', timeout=1)
    assert res_to["status"] == "TIMEOUT"
    if sys.platform == "win32":
        assert len(closed) == 1

    # 3) 无句柄路径：绝不调用 _close_windows_job
    closed.clear()
    monkeypatch.setattr(evidence, "_create_windows_job_for_proc", lambda p: (None, ""))
    orig_popen = evidence.subprocess.Popen

    class _FakeDone:
        pid = 123
        _handle = 0
        returncode = 0

        def communicate(self, timeout=None):
            return ("ok", "")

    monkeypatch.setattr(evidence.subprocess, "Popen", lambda *a, **k: _FakeDone() if k.get("shell") else orig_popen(*a, **k))
    res_none = evidence._run_single_check(proj, "echo ok", timeout=5)
    assert res_none["status"] == "PASS"
    assert closed == []


def test_delayed_job_binding_blocks_early_child_spawn(tmp_path: Path, monkeypatch) -> None:
    import time

    proj = tmp_path / "proj"
    proj.mkdir()
    state = proj / ".agent-state"
    marker = proj / "early_check.txt"
    child_py = tmp_path / "delayed_child.py"
    parent_py = tmp_path / "delayed_parent.py"
    child_py.write_text(
        f"import time\np = {str(marker)!r}\n"
        "for i in range(200):\n"
        "    with open(p, 'a', encoding='utf-8') as fh:\n"
        "        fh.write(f'{i}\\n')\n"
        "    time.sleep(0.05)\n",
        encoding="utf-8",
    )
    parent_py.write_text(
        f"import subprocess, sys\nsubprocess.Popen([sys.executable, {str(child_py)!r}])\n",
        encoding="utf-8",
    )

    orig_create = evidence._create_windows_job_for_proc
    seen_before_bind: list[bool] = []

    def _delayed_create(proc):
        time.sleep(0.3)
        seen_before_bind.append(marker.exists())
        return orig_create(proc)

    monkeypatch.setattr(evidence, "_create_windows_job_for_proc", _delayed_create)
    content = evidence.collect_evidence(proj, state, checks=[f'"{sys.executable}" "{parent_py}"'], timeout=1)
    assert "[TIMEOUT]" in content
    if sys.platform == "win32":
        # 挂起创建：在延迟绑定完成前，目标命令不能提前执行或写文件
        assert seen_before_bind == [False]
    c1 = len(marker.read_text(encoding="utf-8").splitlines()) if marker.exists() else 0
    time.sleep(0.35)
    c2 = len(marker.read_text(encoding="utf-8").splitlines()) if marker.exists() else 0
    assert c1 == c2


def test_job_binding_failure_aborts_without_running_command(tmp_path: Path, monkeypatch) -> None:
    proj = tmp_path / "proj"
    proj.mkdir()
    state = proj / ".agent-state"
    marker = proj / "should_not_exist.txt"
    writer_py = tmp_path / "writer.py"
    writer_py.write_text(f"open({str(marker)!r}, 'w').write('ran')\n", encoding="utf-8")

    monkeypatch.setattr(evidence, "_create_windows_job_for_proc", lambda p: (None, "AssignProcessToJobObject 失败（err=5）"))
    content = evidence.collect_evidence(proj, state, checks=[f'"{sys.executable}" "{writer_py}"'], timeout=5)
    if sys.platform == "win32":
        assert "[ERROR]" in content
        assert "Job Object 绑定失败" in content
        assert not marker.exists()  # 挂起进程直接被杀，未受控命令绝未执行
        assert evidence.verify_evidence_freshness(proj, state, write_missing_stub=False)[0] == "failed"


def test_job_bind_failure_with_cleanup_blocked_reports_both_errors(tmp_path: Path, monkeypatch) -> None:
    proj = tmp_path / "proj"
    proj.mkdir()
    state = proj / ".agent-state"
    orig_popen = evidence.subprocess.Popen

    class _FakeProc:
        pid = 999999
        _handle = 0

    monkeypatch.setattr(evidence.subprocess, "Popen", lambda *a, **k: _FakeProc() if k.get("shell") else orig_popen(*a, **k))
    monkeypatch.setattr(evidence, "_create_windows_job_for_proc", lambda p: (None, "AssignProcessToJobObject 失败（err=5）"))
    monkeypatch.setattr(
        evidence,
        "_terminate_process_tree",
        lambda p, job_handle=None: {"ok": False, "error": "taskkill 退出码 5（Access is denied）", "cleanup_elapsed": 0.02},
    )
    if sys.platform == "win32":
        content = evidence.collect_evidence(proj, state, checks=["echo x"], timeout=5)
        assert "[ERROR]" in content
        assert "无法确认进程已退出" in content
        assert "AssignProcessToJobObject 失败" in content
        assert "Access is denied" in content
        assert "已终止未受控命令" not in content
        assert evidence.verify_evidence_freshness(proj, state, write_missing_stub=False)[0] == "failed"


def test_resume_failure_with_cleanup_failed_reports_both_and_closes_handle(tmp_path: Path, monkeypatch) -> None:
    proj = tmp_path / "proj"
    proj.mkdir()
    state = proj / ".agent-state"
    orig_popen = evidence.subprocess.Popen
    closed: list[int] = []

    class _FakeProc:
        pid = 999999
        _handle = 0

    monkeypatch.setattr(evidence.subprocess, "Popen", lambda *a, **k: _FakeProc() if k.get("shell") else orig_popen(*a, **k))
    monkeypatch.setattr(evidence, "_create_windows_job_for_proc", lambda p: (4242, ""))
    monkeypatch.setattr(evidence, "_resume_windows_process", lambda pid: (False, "未找到可恢复的进程线程"))
    monkeypatch.setattr(
        evidence,
        "_terminate_process_tree",
        lambda p, job_handle=None: {"ok": False, "error": "TerminateJobObject 失败（err=5）", "cleanup_elapsed": 0.03},
    )
    monkeypatch.setattr(evidence, "_close_windows_job", lambda h: closed.append(h))
    if sys.platform == "win32":
        content = evidence.collect_evidence(proj, state, checks=["echo x"], timeout=5)
        assert "[ERROR]" in content
        assert "无法确认进程已退出" in content
        assert "未找到可恢复的进程线程" in content
        assert "TerminateJobObject 失败" in content
        assert closed == [4242]  # 即使恢复与清理双失败，句柄仍恰好释放一次
        assert evidence.verify_evidence_freshness(proj, state, write_missing_stub=False)[0] == "failed"


def test_evidence_stale_after_same_length_edit_non_git(tmp_path: Path) -> None:
    proj = tmp_path / "proj"
    proj.mkdir()
    code = proj / "app.py"
    code.write_text("return True\n", encoding="utf-8")
    state = proj / ".agent-state"

    evidence.collect_evidence(proj, state, checks=[f'"{sys.executable}" -c "print(1)"'])
    assert evidence.verify_evidence_freshness(proj, state)[0] == "valid"

    # 同行数/同字节数修改代码后，旧证据必须判为 stale
    code.write_text("return False\n", encoding="utf-8")
    assert evidence.verify_evidence_freshness(proj, state)[0] == "stale"


def test_evidence_tamper_detected(tmp_path: Path) -> None:
    proj = tmp_path / "proj"
    proj.mkdir()
    state = proj / ".agent-state"
    evidence.collect_evidence(proj, state, checks=[f'"{sys.executable}" -c "print(1)"'])
    assert evidence.verify_evidence_freshness(proj, state)[0] == "valid"

    # 手工篡改 EVIDENCE.md 后必须检出 tampered
    (state / "EVIDENCE.md").write_text("# 伪造通过\n", encoding="utf-8")
    assert evidence.verify_evidence_freshness(proj, state)[0] == "tampered"


def _init_git_repo(repo: Path) -> None:
    subprocess.run(["git", "init"], cwd=str(repo), check=True, capture_output=True)
    subprocess.run(["git", "config", "user.email", "test@example.com"], cwd=str(repo), check=True, capture_output=True)
    subprocess.run(["git", "config", "user.name", "Test"], cwd=str(repo), check=True, capture_output=True)
    (repo / "main.py").write_text("x = 1\n", encoding="utf-8")
    subprocess.run(["git", "add", "main.py"], cwd=str(repo), check=True, capture_output=True)
    subprocess.run(["git", "commit", "-m", "init"], cwd=str(repo), check=True, capture_output=True)


def test_p1_02_git_untracked_chinese_and_space_filename_quotepath(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    repo.mkdir()
    _init_git_repo(repo)
    subprocess.run(["git", "config", "core.quotepath", "true"], cwd=str(repo), check=True, capture_output=True)

    special = repo / "中文 测试.py"
    special.write_text("v = 1\n", encoding="utf-8")
    state = repo / ".agent-state"

    evidence.collect_evidence(repo, state, checks=[f'"{sys.executable}" -c "print(1)"'])
    assert evidence.verify_evidence_freshness(repo, state)[0] == "valid"

    # 修改中文+空格未跟踪文件内容，必须变为 stale
    special.write_text("v = 2\n", encoding="utf-8")
    assert evidence.verify_evidence_freshness(repo, state)[0] == "stale"


def test_p1_03_tracked_agent_state_does_not_invalidate_evidence(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    repo.mkdir()
    _init_git_repo(repo)
    state = repo / ".agent-state"
    state.mkdir()
    (state / "HANDOFF.md").write_text("init\n", encoding="utf-8")
    subprocess.run(["git", "add", ".agent-state/HANDOFF.md"], cwd=str(repo), check=True, capture_output=True)
    subprocess.run(["git", "commit", "-m", "track state"], cwd=str(repo), check=True, capture_output=True)

    evidence.collect_evidence(repo, state, checks=[f'"{sys.executable}" -c "print(1)"'])
    # .agent-state 已入库且写入了 EVIDENCE/STATE/HANDOFF，业务代码未变，证据必须保持 valid
    (state / "HANDOFF.md").write_text("updated handoff\n", encoding="utf-8")
    assert evidence.verify_evidence_freshness(repo, state)[0] == "valid"

    # 修改业务代码后仍能正确判为 stale
    (repo / "main.py").write_text("x = 2\n", encoding="utf-8")
    assert evidence.verify_evidence_freshness(repo, state)[0] == "stale"


def test_p2_01_corrupted_or_invalid_metadata_never_valid(tmp_path: Path) -> None:
    proj = tmp_path / "proj"
    proj.mkdir()
    state = proj / ".agent-state"
    state.mkdir()
    (state / "EVIDENCE.md").write_text("# ok\n", encoding="utf-8")
    valid_sha = evidence._sha256_bytes((state / "EVIDENCE.md").read_bytes())

    bad_payloads = [
        "{not-json",
        "[]",
        '{"schema_version": 2, "overall_status": "valid", "evidence_sha256": "' + valid_sha + '", "fingerprint": "abc", "before_fingerprint": "abc", "after_fingerprint": "abc", "stable": true, "head": "", "checks": [{"status": "PASS", "returncode": 0}]}',
        '{"schema_version": true, "overall_status": "valid", "evidence_sha256": "' + valid_sha + '", "fingerprint": "abc", "before_fingerprint": "abc", "after_fingerprint": "abc", "stable": true, "head": "", "checks": [{"status": "PASS", "returncode": 0}]}',
        '{"schema_version": 1, "overall_status": "valid", "evidence_sha256": "' + valid_sha + '", "fingerprint": "abc", "before_fingerprint": "abc", "after_fingerprint": "abc", "stable": false, "head": "", "checks": [{"status": "PASS", "returncode": 0}]}',
        '{"schema_version": 1, "overall_status": "valid", "evidence_sha256": "' + valid_sha + '", "fingerprint": "abc", "before_fingerprint": "old", "after_fingerprint": "abc", "stable": true, "head": "", "checks": [{"status": "PASS", "returncode": 0}]}',
        '{"schema_version": 1, "overall_status": "bogus", "evidence_sha256": "' + valid_sha + '", "fingerprint": "abc", "before_fingerprint": "abc", "after_fingerprint": "abc", "stable": true, "head": "", "checks": []}',
        '{"schema_version": 1, "overall_status": "valid", "evidence_sha256": "", "fingerprint": "abc", "before_fingerprint": "abc", "after_fingerprint": "abc", "stable": true, "head": "", "checks": [{"status": "PASS", "returncode": 0}]}',
        '{"schema_version": 1, "overall_status": "valid", "evidence_sha256": "' + valid_sha + '", "fingerprint": "abc", "before_fingerprint": "abc", "after_fingerprint": "abc", "stable": true, "head": "", "checks": []}',
        '{"schema_version": 1, "overall_status": "valid", "evidence_sha256": "' + valid_sha + '", "fingerprint": "abc", "before_fingerprint": "abc", "after_fingerprint": "abc", "stable": true, "head": "", "checks": [{"status": "FAIL", "returncode": 1}]}',
        '{"schema_version": 1, "overall_status": "valid", "evidence_sha256": "' + valid_sha + '", "fingerprint": 123, "before_fingerprint": "abc", "after_fingerprint": "abc", "stable": true, "head": "", "checks": "bad"}',
    ]
    for raw in bad_payloads:
        (state / "EVIDENCE.json").write_text(raw, encoding="utf-8")
        st, _ = evidence.verify_evidence_freshness(proj, state, write_missing_stub=False)
        assert st == "corrupted", f"expected corrupted for {raw}, got {st}"


def test_p1_03_git_diff_failure_marks_unavailable(tmp_path: Path, monkeypatch) -> None:
    repo = tmp_path / "repo"
    repo.mkdir()
    _init_git_repo(repo)
    state = repo / ".agent-state"
    evidence.collect_evidence(repo, state, checks=[f'"{sys.executable}" -c "print(1)"'])
    assert evidence.verify_evidence_freshness(repo, state, write_missing_stub=False)[0] == "valid"

    orig = evidence._run_git_bytes

    def _fail_diff(project, args, timeout=15):
        if args and args[0] == "diff":
            return None  # 模拟超时/失败
        return orig(project, args, timeout=timeout)

    monkeypatch.setattr(evidence, "_run_git_bytes", _fail_diff)
    st, _ = evidence.verify_evidence_freshness(repo, state, write_missing_stub=False)
    assert st == "unavailable"


def test_dirty_submodule_marks_evidence_unavailable(tmp_path: Path) -> None:
    sub = tmp_path / "sub_origin"
    sub.mkdir()
    _init_git_repo(sub)

    repo = tmp_path / "main_repo"
    repo.mkdir()
    _init_git_repo(repo)
    subprocess.run(
        ["git", "-c", "protocol.file.allow=always", "submodule", "add", str(sub), "libs/sub"],
        cwd=str(repo),
        check=True,
        capture_output=True,
    )
    subprocess.run(["git", "commit", "-m", "add submodule"], cwd=str(repo), check=True, capture_output=True)

    state = repo / ".agent-state"
    evidence.collect_evidence(repo, state, checks=[f'"{sys.executable}" -c "print(1)"'])
    assert evidence.verify_evidence_freshness(repo, state, write_missing_stub=False)[0] == "valid"

    # 在子模块内新增未跟踪文件 -> 必须判为 unavailable 并指明具体子模块路径
    (repo / "libs" / "sub" / "dirty.txt").write_text("dirty\n", encoding="utf-8")
    st, detail = evidence.verify_evidence_freshness(repo, state, write_missing_stub=False)
    assert st == "unavailable"
    assert "libs/sub" in detail


def test_submodule_with_spaces_and_chinese_path(tmp_path: Path) -> None:
    sub = tmp_path / "sub_origin"
    sub.mkdir()
    _init_git_repo(sub)

    repo = tmp_path / "main_repo"
    repo.mkdir()
    _init_git_repo(repo)
    subprocess.run(["git", "config", "core.quotepath", "true"], cwd=str(repo), check=True, capture_output=True)
    sub_rel = "子模块 目录/my sub"
    subprocess.run(
        ["git", "-c", "protocol.file.allow=always", "submodule", "add", str(sub), sub_rel],
        cwd=str(repo),
        check=True,
        capture_output=True,
    )
    subprocess.run(["git", "commit", "-m", "add special submodule"], cwd=str(repo), check=True, capture_output=True)

    state = repo / ".agent-state"
    evidence.collect_evidence(repo, state, checks=[f'"{sys.executable}" -c "print(1)"'])
    assert evidence.verify_evidence_freshness(repo, state, write_missing_stub=False)[0] == "valid"

    # 弄脏带空格+中文路径的子模块 -> 必须判为 unavailable 且错误信息保留完整路径
    (repo / sub_rel / "dirty.txt").write_text("x\n", encoding="utf-8")
    st, detail = evidence.verify_evidence_freshness(repo, state, write_missing_stub=False)
    assert st == "unavailable"
    assert sub_rel in detail


def test_p2_02_code_mutated_during_check_marked_unstable(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    repo.mkdir()
    _init_git_repo(repo)
    state = repo / ".agent-state"

    mutate_cmd = f'"{sys.executable}" -c "open(\'main.py\', \'w\').write(\'x = 99\\n\')"'
    out = evidence.collect_evidence(repo, state, checks=[mutate_cmd])
    assert "unstable" in out
    st, _ = evidence.verify_evidence_freshness(repo, state, write_missing_stub=False)
    assert st == "unstable"
