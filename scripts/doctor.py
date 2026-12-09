"""agent-kit 体检工具：初始化引导、安装钩子、检查环境、防泄漏扫描。

用法：
  python scripts/doctor.py --init
  python scripts/doctor.py --install-hooks
  python scripts/doctor.py --check
  python scripts/doctor.py --check-leaks [--project <路径>]
"""
from __future__ import annotations

import argparse
import json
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

# 本地缓存/依赖目录排除；tests/ 不再整体排除，夹具里的假密钥用行内 `# leak-ignore` 标记豁免
EXCLUDED_DIRS = {".git", ".agent-kit", ".agent-state", ".venv", "venv", "node_modules", "__pycache__", "local"}

# 扫描保护：含 NUL 空字节按二进制跳过；超过 2MB 的大文件（图片/PDF/数据集）跳过，避免拖慢提交并误报
BINARY_PEEK_BYTES = 4096
MAX_SCAN_BYTES = 2 * 1024 * 1024

HOOK_NAMES = ("post-commit", "post-merge", "pre-commit")


def _is_excluded(path: Path, project: Path) -> bool:
    rel = path.relative_to(project)
    return any(part in EXCLUDED_DIRS for part in rel.parts)


def _is_binary_file(path: Path) -> bool:
    """读前 4KB 判定是否二进制（含 NUL 空字节）；读取失败按二进制跳过。"""
    try:
        with path.open("rb") as fh:
            return b"\x00" in fh.read(BINARY_PEEK_BYTES)
    except OSError:
        return True


def install_hooks(project: Path) -> None:
    git_dir = project / ".git"
    if not git_dir.exists():
        print(f"错误：{project} 不是 git 仓库（缺少 .git）", file=sys.stderr)
        raise SystemExit(1)
    hooks_dir = git_dir / "hooks"
    hooks_dir.mkdir(parents=True, exist_ok=True)
    agent_kit_posix = AGENT_KIT.as_posix()
    for name in HOOK_NAMES:
        src = AGENT_KIT / "hooks" / name
        if not src.exists():
            print(f"跳过（源缺失）：{name}", file=sys.stderr)
            continue
        text = src.read_text(encoding="utf-8").replace("__AGENT_KIT__", agent_kit_posix)
        dest = hooks_dir / name
        dest.write_text(text, encoding="utf-8", newline="\n")
        if os.name != "nt":
            dest.chmod(0o755)
        print(f"已安装 {dest}")


def _check_gitattributes_lf() -> tuple[bool, str]:
    ga = AGENT_KIT / ".gitattributes"
    if not ga.exists():
        return (False, ".gitattributes 缺失")
    text = ga.read_text(encoding="utf-8")
    if "eol=lf" in text or "text=auto" in text:
        return (True, ".gitattributes 已锁定 LF")
    return (False, ".gitattributes 未锁定 LF")


def _check_local_gitignored() -> tuple[bool, str]:
    try:
        out = subprocess.run(
            ["git", "-C", str(AGENT_KIT), "check-ignore", "-q", "local/registry.json"],
            capture_output=True,
            text=True,
            check=False,
        )
        if out.returncode == 0:
            return (True, "local/ 已被 Git 忽略（check-ignore 校验通过）")
        return (False, "local/ 未被 Git 忽略（local/.gitignore 可能缺失，存在泄露风险）")
    except OSError:
        return (False, "无法执行 git check-ignore")


def _check_local_env() -> tuple[bool, str]:
    env = AGENT_KIT / "local" / ".env"
    if env.exists():
        return (True, "local/.env 已配置")
    return (False, "local/.env 未配置（运行 --init 引导生成）")


def _check_hooks_executable() -> tuple[bool, str]:
    """POSIX（macOS/Linux）下校验已安装钩子具备可执行权限；Windows 无执行位，恒通过。"""
    if os.name == "nt":
        return (True, "Windows 无需执行位")
    hooks_dir = AGENT_KIT / ".git" / "hooks"
    installed = [n for n in HOOK_NAMES if (hooks_dir / n).exists()]
    if not installed:
        return (True, "钩子尚未安装（运行 --init 引导）")
    missing = [n for n in installed if not os.access(hooks_dir / n, os.X_OK)]
    if missing:
        return (False, f"钩子缺可执行权限：{', '.join(missing)}（运行 --install-hooks 修复）")
    return (True, f"钩子可执行权限正常（{len(installed)} 个）")


def _uv_command() -> str:
    """优先返回 uv 绝对路径（macOS GUI 客户端不继承 shell PATH，裸 'uv' 会 ENOENT），回退 'uv'。"""
    return shutil.which("uv") or "uv"


def _check_sync_conflicts() -> tuple[bool, str]:
    """扫描已登记项目是否存在未处理的同步冲突残留（.conflict）。"""
    try:
        data = json.loads((AGENT_KIT / "local" / "registry.json").read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return (True, "未登记项目（registry 缺失）")
    projects = [p.get("path", "") if isinstance(p, dict) else p for p in data.get("projects", [])]
    scan_dirs = [
        Path("."),
        Path(".agents") / "rules",
        Path(".codebuddy") / "rules",
        Path(".claude") / "rules",
    ]
    found: list[str] = []
    for path in projects:
        if not path:
            continue
        root = Path(path).expanduser()
        if not root.is_dir():
            continue
        for sub in scan_dirs:
            d = root / sub
            if not d.is_dir():
                continue
            for p in d.glob("*.conflict"):
                found.append(str(p))
    if found:
        preview = "；".join(found[:5]) + (" …" if len(found) > 5 else "")
        return (False, f"发现 {len(found)} 个未处理同步冲突：{preview}")
    return (True, "无未处理同步冲突")


def _load_env_vars() -> dict[str, str]:
    """解析 local/.env（KEY=VALUE，跳过注释/空行，剥离值两端的成对引号）；缺失或解析失败返回空 dict。"""
    env_file = AGENT_KIT / "local" / ".env"
    if not env_file.exists():
        return {}
    result: dict[str, str] = {}
    try:
        for line in env_file.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, _, value = line.partition("=")
            value = value.strip()
            if len(value) >= 2 and value[0] == value[-1] and value[0] in ("\"", "'"):
                value = value[1:-1]
            result[key.strip()] = value
    except OSError:
        pass
    return result


def _probe_connectivity(cmd: list[str], timeout: int = 5, label: str = "") -> tuple[bool, str]:
    """轻量连通性探测（短超时、静默失败），返回 (是否连通, 说明)。"""
    try:
        out = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout, check=False)
        if out.returncode == 0:
            return (True, f"{label} 连通正常")
        return (False, f"{label} 连通失败（退出码 {out.returncode}）")
    except subprocess.TimeoutExpired:
        return (False, f"{label} 连通超时（>{timeout}s）")
    except OSError as exc:
        return (False, f"{label} 无法探测（{exc}）")


def check_env() -> int:
    print("== agent-kit 环境自检 ==")
    hard = [
        ("git", shutil.which("git")),
        ("python", shutil.which("python") or shutil.which("python3")),
        ("uv", shutil.which("uv")),
    ]
    hard_ok = True
    for name, path in hard:
        if not path:
            hard_ok = False
        print(f"[{'OK' if path else '缺失'}] {name}: {path or '-'}")
    lf_ok, lf_msg = _check_gitattributes_lf()
    print(f"[{'OK' if lf_ok else '警告'}] 换行符: {lf_msg}")
    gi_ok, gi_msg = _check_local_gitignored()
    print(f"[{'OK' if gi_ok else '警告'}] 隐私隔离: {gi_msg}")
    env_vars = _load_env_vars()
    if os.name == "nt":
        wsl = shutil.which("wsl")
        print(f"[{'OK' if wsl else '未检测到'}] wsl: {wsl or '-'}")
        distro = env_vars.get("WSL_DISTRO")
        if wsl and distro:
            ok, msg = _probe_connectivity(["wsl", "-d", distro, "-e", "true"], label=f"wsl:{distro}")
            print(f"[{'OK' if ok else '警告'}] WSL 连通性: {msg}")
    if os.name != "nt":  # POSIX（macOS/Linux）需校验钩子可执行权限
        hook_ok, hook_msg = _check_hooks_executable()
        print(f"[{'OK' if hook_ok else '警告'}] 钩子权限: {hook_msg}")
    ssh_alias = env_vars.get("SSH_ALIAS")
    if ssh_alias:
        ok, msg = _probe_connectivity(
            ["ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=5", ssh_alias, "true"],
            timeout=8,  # 外层比 ConnectTimeout=5 多留 3s，避免 Python 强杀抢跑
            label=f"ssh:{ssh_alias}",
        )
        print(f"[{'OK' if ok else '警告'}] SSH 连通性: {msg}")
    env_ok, env_msg = _check_local_env()
    print(f"[{'OK' if env_ok else '未配置'}] local/.env: {env_msg}")
    conf_ok, conf_msg = _check_sync_conflicts()
    print(f"[{'OK' if conf_ok else '警告'}] 同步冲突: {conf_msg}")
    print("环境检查" + ("通过" if hard_ok else "存在缺失项（git/python/uv 为必需）"))
    return 0 if hard_ok else 1


def init_bootstrap(project: Path) -> int:
    print("== agent-kit 初始化引导 ==")
    env = project / "local" / ".env"
    if not env.exists():
        example = project / "local" / ".env.example"
        if example.exists():
            env.write_text(example.read_text(encoding="utf-8"), encoding="utf-8", newline="\n")
            print("已从 local/.env.example 生成 local/.env（请按需填入 WSL_DISTRO / SSH_ALIAS 等）")
    install_hooks(project)
    print("\n== MCP 挂载片段（粘贴到各工具的 MCP 配置）==")
    print(json.dumps({
        "mcpServers": {
            "agent-kit": {
                "command": _uv_command(),
                "args": ["--directory", project.as_posix(), "run", "mcp_server/server.py"],
            }
        }
    }, ensure_ascii=False, indent=2))
    print()
    return check_env()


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
    staged = _staged_files(project)
    if staged:
        targets = [p for p in staged if p.exists() and not _is_excluded(p, project)]
    else:
        targets = _repo_files(project)
    found = 0
    for p in targets:
        if not p.exists():
            continue
        try:
            if p.stat().st_size > MAX_SCAN_BYTES:
                continue  # 超大文件（图片/PDF/数据集）跳过
        except OSError:
            continue
        if _is_binary_file(p):
            continue  # 二进制文件跳过，避免误报
        for lineno, line in enumerate(p.read_text(encoding="utf-8", errors="ignore").splitlines(), 1):
            if "leak-ignore" in line.lower():
                continue  # 显式豁免标记（如单测夹具中的伪造密钥/路径）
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
    parser.add_argument("--init", action="store_true", help="一键初始化：生成 .env、装三钩子、输出 MCP 片段并自检")
    parser.add_argument("--install-hooks", action="store_true", help="安装 post-commit + post-merge + pre-commit 钩子")
    parser.add_argument("--check", action="store_true", help="检查环境")
    parser.add_argument("--check-leaks", action="store_true", help="扫描疑似泄漏（默认扫暂存文件）")
    parser.add_argument("--project", type=str, default=".", help="业务项目根路径（默认当前目录）")
    args = parser.parse_args(argv)

    project = Path(args.project).expanduser().resolve()

    if args.init:
        return init_bootstrap(project)
    if args.install_hooks:
        install_hooks(project)
        return 0
    if args.check:
        return check_env()
    if args.check_leaks:
        return check_leaks(project)

    parser.print_help()
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
