"""path_bridge.py 跨平台路径处理单元测试。

path_bridge 是纯 pathlib/字符串封装，无任何 Windows/macOS 硬编码；
在 macOS 上家目录是原生 POSIX 路径，to_posix / resolve 委托 pathlib 得到正确结果。
"""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

AGENT_KIT = Path(__file__).resolve().parents[1]
MCP_SERVER = AGENT_KIT / "mcp_server"
if str(MCP_SERVER) not in sys.path:
    sys.path.insert(0, str(MCP_SERVER))

import path_bridge


def test_to_posix_expands_home() -> None:
    assert path_bridge.to_posix("~") == Path.home().as_posix()


def test_to_posix_forward_slashes(tmp_path: Path) -> None:
    p = tmp_path / "a b" / "c d"
    out = path_bridge.to_posix(p)
    assert "\\" not in out  # 输出无反斜杠，统一正斜杠
    assert out == p.as_posix()


def test_to_posix_accepts_string(tmp_path: Path) -> None:
    assert path_bridge.to_posix(str(tmp_path / "a" / "b")) == (tmp_path / "a" / "b").as_posix()


def test_to_posix_windows_backslash() -> None:
    # macOS/Linux 上 PosixPath 把反斜杠当普通文件名字符，必须显式替换为 /
    assert path_bridge.to_posix("D:" + "\\" + "dev" + "\\" + "app") == "D:/dev/app"


def test_to_windows_converts_drive_letter() -> None:
    # /d/work/app → 盘符形式（WSL2 路径转 Windows，Phase 2 用）
    out = path_bridge.to_windows("/d/work/app")
    assert out.startswith("D:")
    assert out.replace("\\", "/") == "D:/work/app"


def test_to_windows_plain_path_unchanged() -> None:
    # 非 /盘符/ 形式不做盘符转换，仅正斜杠→反斜杠
    out = path_bridge.to_windows("a/b/c")
    assert out.replace("\\", "/") == "a/b/c"


def test_to_windows_mnt_roundtrip() -> None:
    # /mnt/d/... → 盘符形式（to_wsl 产出的 WSL2 路径可还原）
    out = path_bridge.to_windows("/mnt/d/dev/app")
    assert out.replace("\\", "/") == "D:/dev/app"


def test_to_wsl_windows_drive_backslash() -> None:
    assert path_bridge.to_wsl("D:" + "\\" + "work" + "\\" + "app") == "/mnt/d/work/app"


def test_to_wsl_windows_drive_forward() -> None:
    assert path_bridge.to_wsl("C:/foo/bar") == "/mnt/c/foo/bar"


def test_to_wsl_posix_unchanged() -> None:
    assert path_bridge.to_wsl("/home/user/app") == "/home/user/app"  # leak-ignore: 测试夹具路径


def test_to_wsl_expands_home() -> None:
    assert path_bridge.to_wsl("~") == Path.home().as_posix()


def test_resolve_expands_home() -> None:
    assert path_bridge.resolve("~") == str(Path.home())


def test_resolve_absolute(tmp_path: Path) -> None:
    assert path_bridge.resolve(str(tmp_path / "x")) == str((tmp_path / "x").resolve())


def test_resolve_spaces(tmp_path: Path) -> None:
    d = tmp_path / "My Project"
    d.mkdir()
    assert path_bridge.resolve(str(d / "sub")) == str((d / "sub").resolve())


def test_is_safe_subpath_inside(tmp_path: Path) -> None:
    base = tmp_path / "base"
    base.mkdir()
    child = base / "sub"
    child.mkdir()
    assert path_bridge.is_safe_subpath(base, child)
    assert path_bridge.is_safe_subpath(base, base)  # 含 base 本身


def test_is_safe_subpath_outside(tmp_path: Path) -> None:
    base = tmp_path / "base"
    base.mkdir()
    other = tmp_path / "other"
    other.mkdir()
    assert not path_bridge.is_safe_subpath(base, other)


def test_is_safe_subpath_symlink_escape(tmp_path: Path) -> None:
    base = tmp_path / "base"
    base.mkdir()
    outside = tmp_path / "outside"
    outside.mkdir()
    link = base / "link"
    try:
        link.symlink_to(outside, target_is_directory=True)
    except (OSError, NotImplementedError):
        pytest.skip("当前环境不支持创建符号链接")
    assert not path_bridge.is_safe_subpath(base, link)
