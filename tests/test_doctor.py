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


def test_check_leaks_detects_secret(tmp_path: Path) -> None:
    (tmp_path / "app.py").write_text("api_key = 'abcdefgh12345678'\n", encoding="utf-8")
    assert doctor.check_leaks(tmp_path) == 1


def test_check_leaks_clean(tmp_path: Path) -> None:
    (tmp_path / "app.py").write_text("print('hello')\n", encoding="utf-8")
    assert doctor.check_leaks(tmp_path) == 0


def test_check_leaks_skips_local(tmp_path: Path) -> None:
    (tmp_path / "local").mkdir()
    (tmp_path / "local" / "registry.json").write_text("secret = 'abcdefgh12345678'\n", encoding="utf-8")
    assert doctor.check_leaks(tmp_path) == 0  # local/ 被排除，不误报


def test_check_leaks_skips_tests(tmp_path: Path) -> None:
    (tmp_path / "tests").mkdir()
    (tmp_path / "tests" / "test_fake.py").write_text("api_key = 'abcdefgh12345678'\n", encoding="utf-8")
    assert doctor.check_leaks(tmp_path) == 0  # tests/ 被排除（夹具假密钥不误报）
