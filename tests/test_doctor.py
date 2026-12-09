"""doctor.py 单元测试。"""
from __future__ import annotations

import sys
from pathlib import Path

AGENT_KIT = Path(__file__).resolve().parents[1]
SCRIPTS = AGENT_KIT / "scripts"
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

import doctor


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
    # POSIX（macOS/Linux）下 install_hooks 必须给三个钩子赋予 0o755
    monkeypatch.setattr(doctor.os, "name", "posix")
    proj = tmp_path / "proj"
    (proj / ".git" / "hooks").mkdir(parents=True)
    calls: list[tuple[str, int]] = []
    monkeypatch.setattr(Path, "chmod", lambda self, mode: calls.append((self.name, mode)))
    doctor.install_hooks(proj)
    assert {name for name, _ in calls} == set(doctor.HOOK_NAMES)
    assert all(mode == 0o755 for _, mode in calls)


def test_install_hooks_no_chmod_on_windows(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setattr(doctor.os, "name", "nt")
    proj = tmp_path / "proj"
    (proj / ".git" / "hooks").mkdir(parents=True)
    calls: list[int] = []
    monkeypatch.setattr(Path, "chmod", lambda self, mode: calls.append(mode))
    doctor.install_hooks(proj)
    assert calls == []  # Windows 无执行位，不 chmod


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
