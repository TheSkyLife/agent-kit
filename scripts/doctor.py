"""agent-kit 体检工具：安装钩子、检查环境、防泄漏扫描。

用法：
  python scripts/doctor.py --install-hooks [--project <路径>]
  python scripts/doctor.py --check
  python scripts/doctor.py --check-leaks [--project <路径>]
"""
from __future__ import annotations

import argparse
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

AGENT_KIT = Path(__file__).resolve().parents[1]

LEAK_PATTERNS = [
    (re.compile(r"(?i)(api[_-]?key|secret|token|passw(?:or)?d|access[_-]?key)\s*[:=]\s*['\"]?[A-Za-z0-9_\-./+]{8,}"), "疑似密钥"),
    (re.compile(r"\b(?:10\.\d{1,3}\.\d{1,3}\.\d{1,3}|192\.168\.\d{1,3}\.\d{1,3}|172\.(?:1[6-9]|2\d|3[01])\.\d{1,3}\.\d{1,3})\b"), "内网 IP"),
    (re.compile(r"\b[A-Za-z]:\\[^\s\"']+"), "Windows 绝对路径"),
    (re.compile(r"/(?:Users|home)/[^\s\"']+"), "Unix 家目录绝对路径"),
]

EXCLUDED_DIRS = {".git", ".agent-kit", ".agent-state", ".venv", "venv", "node_modules", "__pycache__"}


def _is_excluded(path: Path, project: Path) -> bool:
    rel = path.relative_to(project)
    return any(part in EXCLUDED_DIRS for part in rel.parts)


def install_hooks(project: Path) -> None:
    git_dir = project / ".git"
    if not git_dir.exists():
        print(f"错误：{project} 不是 git 仓库（缺少 .git）", file=sys.stderr)
        raise SystemExit(1)
    hooks_dir = git_dir / "hooks"
    hooks_dir.mkdir(parents=True, exist_ok=True)
    agent_kit_posix = AGENT_KIT.as_posix()
    for name in ("post-commit", "pre-commit"):
        src = AGENT_KIT / "hooks" / name
        text = src.read_text(encoding="utf-8").replace("__AGENT_KIT__", agent_kit_posix)
        dest = hooks_dir / name
        dest.write_text(text, encoding="utf-8", newline="\n")
        if os.name != "nt":
            dest.chmod(0o755)
        print(f"已安装 {dest}")


def check_env() -> None:
    items = [
        ("git", shutil.which("git")),
        ("python", shutil.which("python") or shutil.which("python3")),
        ("uv", shutil.which("uv")),
    ]
    ok = True
    for name, path in items:
        if not path:
            ok = False
        print(f"[{'OK' if path else '缺失'}] {name}: {path or '-'}")
    if os.name == "nt":
        wsl = shutil.which("wsl")
        print(f"[{'OK' if wsl else '未检测到'}] wsl: {wsl or '-'}")
    print("环境检查" + ("通过" if ok else "存在缺失项"))


def _staged_files(project: Path) -> list[Path]:
    try:
        out = subprocess.run(
            ["git", "-C", str(project), "diff", "--cached", "--name-only"],
            capture_output=True,
            text=True,
            check=False,
        )
        if out.returncode != 0:
            return []
        return [project / line for line in out.stdout.splitlines() if line.strip()]
    except OSError:
        return []


def _repo_files(project: Path) -> list[Path]:
    out = []
    for p in project.rglob("*"):
        if p.is_file() and not _is_excluded(p, project):
            out.append(p)
    return out


def check_leaks(project: Path) -> int:
    targets = _staged_files(project) or _repo_files(project)
    found = 0
    for p in targets:
        if not p.exists():
            continue
        for lineno, line in enumerate(p.read_text(encoding="utf-8", errors="ignore").splitlines(), 1):
            for pattern, label in LEAK_PATTERNS:
                if pattern.search(line):
                    rel = p.relative_to(project).as_posix()
                    print(f"[泄漏-{label}] {rel}:{lineno}: {line.strip()[:80]}")
                    found += 1
    if found:
        print(f"发现 {found} 处疑似泄漏，阻断提交。", file=sys.stderr)
        return 1
    print("防泄漏扫描通过。")
    return 0


def main(argv: list[str] | None = None) -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
        sys.stderr.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(description="agent-kit 体检工具")
    parser.add_argument("--install-hooks", action="store_true", help="安装 post-commit + pre-commit 钩子")
    parser.add_argument("--check", action="store_true", help="检查环境")
    parser.add_argument("--check-leaks", action="store_true", help="扫描疑似泄漏（默认扫暂存文件）")
    parser.add_argument("--project", type=str, default=".", help="业务项目根路径（默认当前目录）")
    args = parser.parse_args(argv)

    project = Path(args.project).expanduser().resolve()

    if args.install_hooks:
        install_hooks(project)
        return 0
    if args.check:
        check_env()
        return 0
    if args.check_leaks:
        return check_leaks(project)

    parser.print_help()
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
