"""doctor.py 单元测试。"""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

AGENT_KIT = Path(__file__).resolve().parents[1]
SCRIPTS = AGENT_KIT / "scripts"
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

import doctor  # noqa: E402


def test_is_excluded(tmp_path: Path) -> None:
    assert doctor._is_excluded(tmp_path / "local" / "registry.json", tmp_path)
    assert doctor._is_excluded(tmp_path / ".git" / "config", tmp_path)
    assert not doctor._is_excluded(tmp_path / "src" / "app.py", tmp_path)
    assert not doctor._is_excluded(tmp_path / "tests" / "test_x.py", tmp_path)  # tests/ 不再整体排除


def test_check_leaks_detects_secret(tmp_path: Path) -> None:
    (tmp_path / "app.py").write_text("api_key = 'abcdefgh12345678'\n", encoding="utf-8")  # leak-ignore
    assert doctor.check_leaks(tmp_path) == 1


def test_check_leaks_clean(tmp_path: Path) -> None:
    (tmp_path / "app.py").write_text("print('hello')\n", encoding="utf-8")
    assert doctor.check_leaks(tmp_path) == 0


def test_check_leaks_skips_local(tmp_path: Path) -> None:
    (tmp_path / "local").mkdir()
    (tmp_path / "local" / "registry.json").write_text("secret = 'abcdefgh12345678'\n", encoding="utf-8")  # leak-ignore
    assert doctor.check_leaks(tmp_path) == 0  # local/ 被排除，不误报


def test_check_leaks_ignores_marked_line(tmp_path: Path) -> None:
    # 行内 # leak-ignore 标记豁免该行（替代过去整体排除 tests/）
    (tmp_path / "tests").mkdir()
    (tmp_path / "tests" / "test_fake.py").write_text("api_key = 'abcdefgh12345678'  # leak-ignore\n", encoding="utf-8")  # leak-ignore
    assert doctor.check_leaks(tmp_path) == 0


# ---- macOS / 跨平台专项 ----


def test_check_leaks_detects_macos_home_path(tmp_path: Path) -> None:
    # macOS/Linux 家目录绝对路径须被 Unix 家目录模式拦截（与 Windows 驱动器路径同级）
    (tmp_path / "app.py").write_text("data_dir = '/Users/zhang/dev/data'\n", encoding="utf-8")  # leak-ignore
    assert doctor.check_leaks(tmp_path) == 1


def test_check_leaks_detects_linux_home_path(tmp_path: Path) -> None:
    (tmp_path / "app.py").write_text("data_dir = '/home/zhang/dev/data'\n", encoding="utf-8")  # leak-ignore
    assert doctor.check_leaks(tmp_path) == 1


def test_uv_command_returns_absolute_when_found(monkeypatch) -> None:
    monkeypatch.setattr(doctor.shutil, "which", lambda _: "/Users/name/.local/bin/uv")  # leak-ignore
    assert doctor._uv_command() == "/Users/name/.local/bin/uv"  # leak-ignore


def test_uv_command_falls_back_to_bare_uv(monkeypatch) -> None:
    monkeypatch.setattr(doctor.shutil, "which", lambda _: None)
    assert doctor._uv_command() == "uv"


def test_check_hooks_executable_posix_all_ok(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setattr(doctor.os, "name", "posix")
    hooks_dir = tmp_path / ".git" / "hooks"
    hooks_dir.mkdir(parents=True)
    for n in doctor.HOOK_NAMES:
        (hooks_dir / n).write_text("#!/bin/sh\n", encoding="utf-8")
    monkeypatch.setattr(doctor, "AGENT_KIT", tmp_path)
    monkeypatch.setattr(doctor.os, "access", lambda p, m: True)
    ok, msg = doctor._check_hooks_executable()
    assert ok
    assert "可执行权限正常" in msg


def test_check_hooks_executable_posix_missing_exec(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setattr(doctor.os, "name", "posix")
    hooks_dir = tmp_path / ".git" / "hooks"
    hooks_dir.mkdir(parents=True)
    (hooks_dir / "post-commit").write_text("#!/bin/sh\n", encoding="utf-8")
    monkeypatch.setattr(doctor, "AGENT_KIT", tmp_path)
    monkeypatch.setattr(doctor.os, "access", lambda p, m: "post-commit" not in str(p))
    ok, msg = doctor._check_hooks_executable()
    assert not ok
    assert "post-commit" in msg


def test_check_hooks_executable_windows_always_ok(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setattr(doctor.os, "name", "nt")
    monkeypatch.setattr(doctor, "AGENT_KIT", tmp_path)
    ok, msg = doctor._check_hooks_executable()
    assert ok
    assert "无需执行位" in msg


def test_install_hooks_chmod_755_on_posix(tmp_path: Path, monkeypatch) -> None:
    # POSIX（macOS/Linux）下 install_hooks 必须给所有扫描到的钩子赋予 0o755（含 P1-B 新增的 session-start/pre-compact）
    monkeypatch.setattr(doctor.os, "name", "posix")
    proj = tmp_path / "proj"
    (proj / ".git" / "hooks").mkdir(parents=True)
    calls: list[tuple[str, int]] = []
    monkeypatch.setattr(Path, "chmod", lambda self, mode: calls.append((self.name, mode)))
    doctor.install_hooks(proj)
    assert {name for name, _ in calls} == {p.name for p in (AGENT_KIT / "hooks").iterdir() if p.is_file()}
    assert all(mode == 0o755 for _, mode in calls)


def test_install_hooks_no_chmod_on_windows(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setattr(doctor.os, "name", "nt")
    proj = tmp_path / "proj"
    (proj / ".git" / "hooks").mkdir(parents=True)
    calls: list[int] = []
    monkeypatch.setattr(Path, "chmod", lambda self, mode: calls.append(mode))
    doctor.install_hooks(proj)
    assert calls == []  # Windows 无执行位，不 chmod


def test_install_hooks_scans_directory(tmp_path: Path, monkeypatch) -> None:
    # 动态扫描：hooks/ 下新增模板（不在 HOOK_NAMES 内）也会被安装，且 __AGENT_KIT__ 占位符被替换
    monkeypatch.setattr(doctor.os, "name", "nt")
    src = tmp_path / "hooks"
    src.mkdir()
    (src / "pre-push").write_text("#!/bin/sh\necho __AGENT_KIT__\n", encoding="utf-8")
    (src / "post-commit").write_text("#!/bin/sh\n", encoding="utf-8")
    monkeypatch.setattr(doctor, "AGENT_KIT", tmp_path)
    proj = tmp_path / "proj"
    (proj / ".git" / "hooks").mkdir(parents=True)
    doctor.install_hooks(proj)
    assert "pre-push" not in doctor.HOOK_NAMES  # 证明靠目录扫描而非 HOOK_NAMES 安装
    dest = proj / ".git" / "hooks" / "pre-push"
    assert dest.exists()
    text = dest.read_text(encoding="utf-8")
    assert "__AGENT_KIT__" not in text  # 占位符已替换为 AGENT_KIT 路径
    assert tmp_path.as_posix() in text
    assert (proj / ".git" / "hooks" / "post-commit").exists()


def test_check_env_darwin_prints_hooks(capsys, monkeypatch) -> None:
    monkeypatch.setattr(doctor.os, "name", "posix")
    monkeypatch.setattr(doctor.shutil, "which", lambda _: "/usr/bin/tool")
    monkeypatch.setattr(doctor, "_load_env_vars", lambda: {})
    monkeypatch.setattr(doctor, "_check_gitattributes_lf", lambda: (True, "ok"))
    monkeypatch.setattr(doctor, "_check_local_gitignored", lambda: (True, "ok"))
    monkeypatch.setattr(doctor, "_check_hooks_executable", lambda: (True, "钩子可执行权限正常（3 个）"))
    monkeypatch.setattr(doctor, "_check_local_env", lambda: (True, "ok"))
    monkeypatch.setattr(doctor, "_check_sync_conflicts", lambda: (True, "无未处理同步冲突"))
    rc = doctor.check_env()
    out = capsys.readouterr().out
    assert rc == 0
    assert "钩子权限" in out


def test_check_env_windows_no_hooks_line(capsys, monkeypatch) -> None:
    monkeypatch.setattr(doctor.os, "name", "nt")
    monkeypatch.setattr(doctor.shutil, "which", lambda _: "/usr/bin/tool")
    monkeypatch.setattr(doctor, "_load_env_vars", lambda: {})
    monkeypatch.setattr(doctor, "_check_gitattributes_lf", lambda: (True, "ok"))
    monkeypatch.setattr(doctor, "_check_local_gitignored", lambda: (True, "ok"))
    monkeypatch.setattr(doctor, "_check_hooks_executable", lambda: (True, "钩子可执行权限正常"))
    monkeypatch.setattr(doctor, "_check_local_env", lambda: (True, "ok"))
    monkeypatch.setattr(doctor, "_check_sync_conflicts", lambda: (True, "无未处理同步冲突"))
    rc = doctor.check_env()
    out = capsys.readouterr().out
    assert rc == 0
    assert "钩子权限" not in out


# ---- 扫描保护：二进制 / 超大文件跳过 + 同步冲突扫描 ----


def test_check_leaks_skips_binary_file(tmp_path: Path) -> None:
    # 含 NUL 空字节的文件整体跳过，不扫、不误报（文本部分拼接构造，避免源文件含字面密钥）
    content = ("api_key = '" + "abcdefgh12345678" + "'\n").encode() + b"\x00\x01\x02"
    (tmp_path / "data.bin").write_bytes(content)
    assert doctor.check_leaks(tmp_path) == 0


def test_check_leaks_skips_large_file(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setattr(doctor, "MAX_SCAN_BYTES", 10)
    content = ("api_key = '" + "abcdefgh12345678" + "'\n") * 10
    (tmp_path / "big.csv").write_text(content, encoding="utf-8")
    assert doctor.check_leaks(tmp_path) == 0


def test_check_sync_conflicts_detects(tmp_path: Path, monkeypatch) -> None:
    import json
    proj = tmp_path / "proj"
    (proj / ".agents" / "rules").mkdir(parents=True)
    (proj / ".agents" / "rules" / "workflow.md.conflict").write_text("x", encoding="utf-8")
    (proj / ".claude" / "rules").mkdir(parents=True)
    (proj / ".claude" / "rules" / "rules.md.conflict").write_text("x", encoding="utf-8")
    (tmp_path / "local").mkdir()
    (tmp_path / "local" / "registry.json").write_text(
        json.dumps({"projects": [{"id": "local_x", "path": str(proj)}]}), encoding="utf-8"
    )
    monkeypatch.setattr(doctor, "AGENT_KIT", tmp_path)
    ok, msg = doctor._check_sync_conflicts()
    assert not ok
    assert "冲突" in msg
    assert ".agents" in msg
    assert ".claude" in msg


def test_check_sync_conflicts_clean(tmp_path: Path, monkeypatch) -> None:
    import json
    (tmp_path / "local").mkdir()
    (tmp_path / "local" / "registry.json").write_text(json.dumps({"projects": []}), encoding="utf-8")
    monkeypatch.setattr(doctor, "AGENT_KIT", tmp_path)
    ok, msg = doctor._check_sync_conflicts()
    assert ok


# === 连通性探测 + local/.env 解析 ===


def test_load_env_vars_parses(tmp_path: Path, monkeypatch) -> None:
    (tmp_path / "local").mkdir()
    (tmp_path / "local" / ".env").write_text(
        "# 注释\nWSL_DISTRO=Ubuntu-22.04\nSSH_ALIAS=prod\n\nEMPTY=\n", encoding="utf-8"
    )
    monkeypatch.setattr(doctor, "AGENT_KIT", tmp_path)
    env = doctor._load_env_vars()
    assert env["WSL_DISTRO"] == "Ubuntu-22.04"
    assert env["SSH_ALIAS"] == "prod"
    assert env["EMPTY"] == ""
    assert "#" not in env  # 注释行被跳过


def test_load_env_vars_missing_file(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setattr(doctor, "AGENT_KIT", tmp_path)
    assert doctor._load_env_vars() == {}


def test_load_env_vars_strips_quotes(tmp_path: Path, monkeypatch) -> None:
    (tmp_path / "local").mkdir()
    (tmp_path / "local" / ".env").write_text(
        'WSL_DISTRO="Ubuntu-22.04"\nSSH_ALIAS=\'prod-server\'\n', encoding="utf-8"
    )
    monkeypatch.setattr(doctor, "AGENT_KIT", tmp_path)
    env = doctor._load_env_vars()
    assert env["WSL_DISTRO"] == "Ubuntu-22.04"
    assert env["SSH_ALIAS"] == "prod-server"


def test_probe_connectivity_success(monkeypatch) -> None:
    class R:
        returncode = 0
    monkeypatch.setattr(doctor.subprocess, "run", lambda *a, **k: R())
    ok, msg = doctor._probe_connectivity(["wsl", "-e", "true"], label="wsl:U")
    assert ok
    assert "连通正常" in msg


def test_probe_connectivity_failure(monkeypatch) -> None:
    class R:
        returncode = 1
    monkeypatch.setattr(doctor.subprocess, "run", lambda *a, **k: R())
    ok, msg = doctor._probe_connectivity(["ssh", "x", "true"], label="ssh:x")
    assert not ok
    assert "退出码" in msg


def test_probe_connectivity_timeout(monkeypatch) -> None:
    def _boom(*a, **k):
        raise doctor.subprocess.TimeoutExpired(cmd="x", timeout=5)
    monkeypatch.setattr(doctor.subprocess, "run", _boom)
    ok, msg = doctor._probe_connectivity(["ssh", "x", "true"], label="ssh:x")
    assert not ok
    assert "超时" in msg


def test_probe_connectivity_oserror(monkeypatch) -> None:
    def _boom(*a, **k):
        raise OSError("command not found")
    monkeypatch.setattr(doctor.subprocess, "run", _boom)
    ok, msg = doctor._probe_connectivity(["ssh", "x", "true"], label="ssh:x")
    assert not ok
    assert "无法探测" in msg


def test_check_env_windows_probes_wsl(capsys, monkeypatch) -> None:
    monkeypatch.setattr(doctor.os, "name", "nt")
    monkeypatch.setattr(doctor.shutil, "which", lambda _: "/usr/bin/tool")
    monkeypatch.setattr(doctor, "_load_env_vars", lambda: {"WSL_DISTRO": "Ubuntu-22.04"})
    monkeypatch.setattr(doctor, "_probe_connectivity", lambda cmd, **k: (True, "wsl:Ubuntu-22.04 连通正常"))
    monkeypatch.setattr(doctor, "_check_gitattributes_lf", lambda: (True, "ok"))
    monkeypatch.setattr(doctor, "_check_local_gitignored", lambda: (True, "ok"))
    monkeypatch.setattr(doctor, "_check_local_env", lambda: (True, "ok"))
    monkeypatch.setattr(doctor, "_check_sync_conflicts", lambda: (True, "无未处理同步冲突"))
    doctor.check_env()
    out = capsys.readouterr().out
    assert "WSL 连通性" in out


def test_check_env_probes_ssh(capsys, monkeypatch) -> None:
    monkeypatch.setattr(doctor.os, "name", "posix")
    monkeypatch.setattr(doctor.shutil, "which", lambda _: "/usr/bin/tool")
    monkeypatch.setattr(doctor, "_load_env_vars", lambda: {"SSH_ALIAS": "prod-server"})
    captured: dict = {}
    monkeypatch.setattr(
        doctor, "_probe_connectivity",
        lambda cmd, **k: (captured.update(cmd=cmd, **k) or (True, "ssh:prod-server 连通正常")),
    )
    monkeypatch.setattr(doctor, "_check_gitattributes_lf", lambda: (True, "ok"))
    monkeypatch.setattr(doctor, "_check_local_gitignored", lambda: (True, "ok"))
    monkeypatch.setattr(doctor, "_check_hooks_executable", lambda: (True, "ok"))
    monkeypatch.setattr(doctor, "_check_local_env", lambda: (True, "ok"))
    monkeypatch.setattr(doctor, "_check_sync_conflicts", lambda: (True, "无未处理同步冲突"))
    doctor.check_env()
    out = capsys.readouterr().out
    assert "SSH 连通性" in out
    assert captured["timeout"] == 8  # SSH 外层超时比 ConnectTimeout=5 多留 3s 缓冲


def test_check_env_no_probe_without_config(capsys, monkeypatch) -> None:
    # 未配置 WSL_DISTRO / SSH_ALIAS 时不做任何连通性探测
    monkeypatch.setattr(doctor.os, "name", "nt")
    monkeypatch.setattr(doctor.shutil, "which", lambda _: "/usr/bin/tool")
    monkeypatch.setattr(doctor, "_load_env_vars", lambda: {})
    calls: list[list[str]] = []
    monkeypatch.setattr(doctor, "_probe_connectivity", lambda cmd, **k: (calls.append(list(cmd)) or (True, "ok")))
    monkeypatch.setattr(doctor, "_check_gitattributes_lf", lambda: (True, "ok"))
    monkeypatch.setattr(doctor, "_check_local_gitignored", lambda: (True, "ok"))
    monkeypatch.setattr(doctor, "_check_local_env", lambda: (True, "ok"))
    monkeypatch.setattr(doctor, "_check_sync_conflicts", lambda: (True, "无未处理同步冲突"))
    doctor.check_env()
    out = capsys.readouterr().out
    assert calls == []  # 无任何连通性探测
    assert "连通性" not in out


# === --status / --status --json / --fix / --fix --dry-run 专项 ===


def _mock_status_ok(monkeypatch) -> None:
    monkeypatch.setattr(doctor.os, "name", "posix")
    monkeypatch.setattr(doctor.shutil, "which", lambda _: "/usr/bin/tool")
    monkeypatch.setattr(doctor, "_load_env_vars", lambda: {})
    monkeypatch.setattr(doctor, "_check_gitattributes_lf", lambda: (True, "ok"))
    monkeypatch.setattr(doctor, "_check_local_gitignored", lambda: (True, "ok"))
    monkeypatch.setattr(doctor, "_check_hooks_executable", lambda: (True, "ok"))
    monkeypatch.setattr(doctor, "_check_local_env", lambda: (True, "ok"))
    monkeypatch.setattr(doctor, "_check_sync_conflicts", lambda: (True, "无未处理同步冲突"))


def test_status_all_ok(capsys, monkeypatch) -> None:
    _mock_status_ok(monkeypatch)
    rc = doctor.status()
    out = capsys.readouterr().out
    assert rc == 0
    assert "全部通过" in out


def test_status_reports_failure(capsys, monkeypatch) -> None:
    _mock_status_ok(monkeypatch)
    monkeypatch.setattr(doctor, "_check_gitattributes_lf", lambda: (False, ".gitattributes 缺失"))
    rc = doctor.status()
    out = capsys.readouterr().out
    assert rc != 0
    assert "未通过" in out


def test_status_json_parseable(capsys, monkeypatch) -> None:
    import json

    _mock_status_ok(monkeypatch)
    rc = doctor.status_json()
    out = capsys.readouterr().out
    assert rc == 0
    payload = json.loads(out)
    assert isinstance(payload, list) and payload
    for item in payload:
        assert isinstance(item["name"], str)
        assert isinstance(item["ok"], bool)
        assert isinstance(item["msg"], str)


def _mock_fix_env(monkeypatch, tmp_path) -> None:
    monkeypatch.setattr(doctor, "AGENT_KIT", tmp_path)
    monkeypatch.setattr(doctor.shutil, "which", lambda _: "/usr/bin/tool")
    monkeypatch.setattr(doctor, "_load_env_vars", lambda: {})
    monkeypatch.setattr(doctor, "_check_local_gitignored", lambda: (True, "ok"))
    monkeypatch.setattr(doctor, "_check_sync_conflicts", lambda: (True, "无未处理同步冲突"))
    monkeypatch.setattr(doctor, "_check_hooks_executable", lambda: (True, "ok"))
    monkeypatch.setattr(doctor, "_hooks_installed", lambda: True)


def test_fix_copies_env_from_example(tmp_path, monkeypatch) -> None:
    _mock_fix_env(monkeypatch, tmp_path)
    monkeypatch.setattr(doctor, "_check_gitattributes_lf", lambda: (True, "ok"))
    (tmp_path / "local").mkdir()
    (tmp_path / "local" / ".env.example").write_text("WSL_DISTRO=Ubuntu\n", encoding="utf-8")
    assert doctor._run_fix(dry_run=False) == 0
    assert (tmp_path / "local" / ".env").read_text(encoding="utf-8") == "WSL_DISTRO=Ubuntu\n"


def test_fix_writes_gitattributes(tmp_path, monkeypatch) -> None:
    _mock_fix_env(monkeypatch, tmp_path)
    monkeypatch.setattr(doctor, "_check_local_env", lambda: (True, "ok"))
    assert doctor._run_fix(dry_run=False) == 0
    assert "eol=lf" in (tmp_path / ".gitattributes").read_text(encoding="utf-8")


def test_fix_installs_hooks(tmp_path, monkeypatch) -> None:
    _mock_fix_env(monkeypatch, tmp_path)
    monkeypatch.setattr(doctor, "_check_gitattributes_lf", lambda: (True, "ok"))
    monkeypatch.setattr(doctor, "_check_local_env", lambda: (True, "ok"))
    state = {"installed": False}
    calls: list[Path] = []
    monkeypatch.setattr(doctor, "_hooks_installed", lambda: state["installed"])

    def _fake_install(proj):
        calls.append(proj)
        state["installed"] = True
        return True

    monkeypatch.setattr(doctor, "install_hooks", _fake_install)
    assert doctor._run_fix(dry_run=False) == 0
    assert calls == [tmp_path]


def test_fix_dry_run_writes_nothing(tmp_path, monkeypatch) -> None:
    _mock_fix_env(monkeypatch, tmp_path)
    monkeypatch.setattr(doctor, "_hooks_installed", lambda: False)
    install_calls: list[Path] = []
    monkeypatch.setattr(doctor, "install_hooks", lambda proj: install_calls.append(proj))
    (tmp_path / "local").mkdir()
    (tmp_path / "local" / ".env.example").write_text("X=1\n", encoding="utf-8")
    assert doctor._run_fix(dry_run=True) == 0
    assert not (tmp_path / ".gitattributes").exists()
    assert not (tmp_path / "local" / ".env").exists()
    assert install_calls == []


def test_fix_reports_unfixable_tools(tmp_path, capsys, monkeypatch) -> None:
    _mock_fix_env(monkeypatch, tmp_path)
    monkeypatch.setattr(doctor.shutil, "which", lambda _: None)
    monkeypatch.setattr(doctor, "_check_gitattributes_lf", lambda: (True, "ok"))
    monkeypatch.setattr(doctor, "_check_local_env", lambda: (True, "ok"))
    rc = doctor._run_fix(dry_run=False)
    out = capsys.readouterr().out
    assert rc != 0
    assert "无法自动安装" in out


def test_main_json_requires_status(monkeypatch) -> None:
    with pytest.raises(SystemExit) as exc:
        doctor.main(["--json"])
    assert exc.value.code == 2


def test_main_dry_run_requires_fix(monkeypatch) -> None:
    with pytest.raises(SystemExit) as exc:
        doctor.main(["--dry-run"])
    assert exc.value.code == 2


# === Round 2 修复：B1 dry-run 混用 / B2 _run_fix 状态项 / B3 install_hooks 失败 / B4 动态 _hooks_installed ===


def test_fix_reports_privacy_isolation_failure(tmp_path, monkeypatch) -> None:
    _mock_fix_env(monkeypatch, tmp_path)
    monkeypatch.setattr(doctor, "_check_local_gitignored", lambda: (False, "local/ 未被 Git 忽略"))
    monkeypatch.setattr(doctor, "_check_gitattributes_lf", lambda: (True, "ok"))
    monkeypatch.setattr(doctor, "_check_local_env", lambda: (True, "ok"))
    assert doctor._run_fix(dry_run=False) == 1


def test_fix_reports_sync_conflict_failure(tmp_path, monkeypatch) -> None:
    _mock_fix_env(monkeypatch, tmp_path)
    monkeypatch.setattr(doctor, "_check_sync_conflicts", lambda: (False, "发现 1 个未处理同步冲突"))
    monkeypatch.setattr(doctor, "_check_gitattributes_lf", lambda: (True, "ok"))
    monkeypatch.setattr(doctor, "_check_local_env", lambda: (True, "ok"))
    assert doctor._run_fix(dry_run=False) == 1


def test_fix_reports_connectivity_failure(tmp_path, monkeypatch) -> None:
    _mock_fix_env(monkeypatch, tmp_path)
    monkeypatch.setattr(doctor.os, "name", "nt")
    monkeypatch.setattr(doctor, "_load_env_vars", lambda: {"WSL_DISTRO": "Ubuntu-22.04"})
    monkeypatch.setattr(doctor, "_probe_connectivity", lambda cmd, **k: (False, "wsl:Ubuntu-22.04 连通失败"))
    monkeypatch.setattr(doctor, "_check_gitattributes_lf", lambda: (True, "ok"))
    monkeypatch.setattr(doctor, "_check_local_env", lambda: (True, "ok"))
    assert doctor._run_fix(dry_run=False) == 1


def test_install_hooks_returns_false_when_source_missing(tmp_path, monkeypatch) -> None:
    monkeypatch.setattr(doctor.os, "name", "nt")
    monkeypatch.setattr(doctor, "AGENT_KIT", tmp_path)  # tmp_path 下无 hooks/ 源目录
    proj = tmp_path / "proj"
    (proj / ".git" / "hooks").mkdir(parents=True)
    assert doctor.install_hooks(proj) is False


def test_install_hooks_resolves_worktree_gitdir_file(tmp_path, monkeypatch) -> None:
    """worktree 下 .git 是 gitdir 指针文件：install_hooks 须解析真实 hooks 目录而非崩溃。"""
    monkeypatch.setattr(doctor, "AGENT_KIT", tmp_path)
    (tmp_path / "hooks").mkdir()
    (tmp_path / "hooks" / "post-commit").write_text("#!/bin/sh\n# __AGENT_KIT__\n", encoding="utf-8")
    proj = tmp_path / "proj"
    proj.mkdir()
    common = tmp_path / "common.git"
    (common / "hooks").mkdir(parents=True)
    (proj / ".git").write_text(f"gitdir: {common}\n", encoding="utf-8")
    # 令 git rev-parse 走失败分支，触发 gitdir 指针回退解析
    monkeypatch.setattr(
        doctor.subprocess,
        "run",
        lambda *a, **k: doctor.subprocess.CompletedProcess(a[0], 128, "", "fatal: not a git repository"),
    )
    assert doctor.install_hooks(proj) is True
    assert (common / "hooks" / "post-commit").exists()


def test_hooks_installed_resolves_worktree_gitdir_file(tmp_path, monkeypatch) -> None:
    """worktree 下 _hooks_installed 须核对真实 hooks 目录而非 AGENT_KIT/.git/hooks。"""
    src = tmp_path / "hooks"
    src.mkdir()
    (src / "post-commit").write_text("#!/bin/sh\n", encoding="utf-8")
    common = tmp_path / "common.git"
    (common / "hooks").mkdir(parents=True)
    installed = common / "hooks" / "post-commit"
    installed.write_text("#!/bin/sh\n", encoding="utf-8")
    if doctor.os.name != "nt":
        installed.chmod(0o755)  # POSIX 下 _hooks_installed 还要求可执行位
    (tmp_path / ".git").write_text(f"gitdir: {common}\n", encoding="utf-8")
    monkeypatch.setattr(doctor, "AGENT_KIT", tmp_path)
    monkeypatch.setattr(
        doctor.subprocess,
        "run",
        lambda *a, **k: doctor.subprocess.CompletedProcess(a[0], 128, "", "fatal: not a git repository"),
    )
    assert doctor._hooks_installed() is True


def test_fix_returns_nonzero_when_hooks_source_missing(tmp_path, monkeypatch) -> None:
    # 真实安装失败：AGENT_KIT/hooks 源目录缺失 → install_hooks 失败 → _run_fix 计入 remaining
    monkeypatch.setattr(doctor, "AGENT_KIT", tmp_path)
    monkeypatch.setattr(doctor.shutil, "which", lambda _: "/usr/bin/tool")
    monkeypatch.setattr(doctor, "_load_env_vars", lambda: {})
    monkeypatch.setattr(doctor, "_check_local_gitignored", lambda: (True, "ok"))
    monkeypatch.setattr(doctor, "_check_sync_conflicts", lambda: (True, "无未处理同步冲突"))
    monkeypatch.setattr(doctor, "_check_gitattributes_lf", lambda: (True, "ok"))
    monkeypatch.setattr(doctor, "_check_local_env", lambda: (True, "ok"))
    (tmp_path / ".git" / "hooks").mkdir(parents=True)
    assert doctor._run_fix(dry_run=False) == 1


def test_hooks_installed_detects_missing_new_template(tmp_path, monkeypatch) -> None:
    monkeypatch.setattr(doctor.os, "name", "nt")
    src = tmp_path / "hooks"
    src.mkdir()
    (src / "post-commit").write_text("#!/bin/sh\n", encoding="utf-8")
    (src / "session-start").write_text("#!/bin/sh\n", encoding="utf-8")  # P1-B 新增模板
    hooks_dir = tmp_path / ".git" / "hooks"
    hooks_dir.mkdir(parents=True)
    (hooks_dir / "post-commit").write_text("#!/bin/sh\n", encoding="utf-8")  # 旧钩子已装
    monkeypatch.setattr(doctor, "AGENT_KIT", tmp_path)
    assert doctor._hooks_installed() is False  # session-start 未安装


def test_hooks_installed_all_templates_installed(tmp_path, monkeypatch) -> None:
    monkeypatch.setattr(doctor.os, "name", "nt")
    src = tmp_path / "hooks"
    src.mkdir()
    for n in ("post-commit", "session-start"):
        (src / n).write_text("#!/bin/sh\n", encoding="utf-8")
    hooks_dir = tmp_path / ".git" / "hooks"
    hooks_dir.mkdir(parents=True)
    for n in ("post-commit", "session-start"):
        (hooks_dir / n).write_text("#!/bin/sh\n", encoding="utf-8")
    monkeypatch.setattr(doctor, "AGENT_KIT", tmp_path)
    assert doctor._hooks_installed() is True


def test_hooks_installed_posix_requires_exec(tmp_path, monkeypatch) -> None:
    monkeypatch.setattr(doctor.os, "name", "posix")
    src = tmp_path / "hooks"
    src.mkdir()
    (src / "post-commit").write_text("#!/bin/sh\n", encoding="utf-8")
    hooks_dir = tmp_path / ".git" / "hooks"
    hooks_dir.mkdir(parents=True)
    (hooks_dir / "post-commit").write_text("#!/bin/sh\n", encoding="utf-8")
    monkeypatch.setattr(doctor, "AGENT_KIT", tmp_path)
    monkeypatch.setattr(doctor.os, "access", lambda p, m: False)  # 无执行权限
    assert doctor._hooks_installed() is False


@pytest.mark.parametrize("op", ["--init", "--check", "--check-leaks"])
def test_main_dry_run_conflicts_with_other_ops(op) -> None:
    with pytest.raises(SystemExit) as exc:
        doctor.main([op, "--fix", "--dry-run"])
    assert exc.value.code == 2


def test_main_dry_run_conflicts_with_install_hooks(tmp_path) -> None:
    # 复现：--install-hooks --fix --dry-run 曾返回 0 并写入钩子；现须 argparse error 且不写任何文件
    hooks_dir = tmp_path / ".git" / "hooks"
    hooks_dir.mkdir(parents=True)
    (hooks_dir / "existing").write_text("x", encoding="utf-8")
    before = sorted(p.name for p in hooks_dir.iterdir())
    with pytest.raises(SystemExit) as exc:
        doctor.main(["--install-hooks", "--fix", "--dry-run", "--project", str(tmp_path)])
    assert exc.value.code == 2
    after = sorted(p.name for p in hooks_dir.iterdir())
    assert after == before
