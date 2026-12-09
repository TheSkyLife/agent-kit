"""跨平台路径桥接：Windows / macOS / Linux 路径互转与安全校验。"""
from __future__ import annotations

import os
import re
from pathlib import Path


def to_posix(path: str | os.PathLike) -> str:
    """转 POSIX 正斜杠路径（展开 ~；兼容 Windows 盘符、macOS/Linux 家目录、带空格路径）。"""
    return Path(path).expanduser().as_posix().replace("\\", "/")


def to_wsl(path: str | os.PathLike) -> str:
    """Windows 盘符路径 → WSL2 挂载路径（盘符转 /mnt/<盘符>/...）；POSIX 路径原样返回。"""
    s = str(path)
    m = re.match(r"^([A-Za-z]):[\\/](.*)$", s)
    if m:
        rest = m.group(2).replace("\\", "/")
        return f"/mnt/{m.group(1).lower()}/{rest}"
    return to_posix(s)


def to_windows(path: str | os.PathLike) -> str:
    """POSIX 路径转 Windows（正斜杠 → 反斜杠并转盘符；支持 /mnt/<盘符>/ 与 /<盘符>/ 两种 WSL 风格）。"""
    p = str(path).replace("/", "\\")
    # 形如 /mnt/d/... 转盘符加冒号
    if p.startswith("\\mnt\\") and len(p) >= 7 and p[5].isalpha() and p[6] == "\\":
        p = p[5].upper() + ":" + p[6:]
    # 形如 /d/... 的首段字母转盘符加冒号
    elif p.startswith("\\") and len(p) > 2 and p[2] == "\\" and p[1].isalpha():
        p = p[1].upper() + ":" + p[2:]
    return p


def resolve(path: str | os.PathLike) -> str:
    """展开 ~ 并解析为绝对路径（含符号链接解析，兼容带空格路径）。"""
    return str(Path(path).expanduser().resolve())


def is_safe_subpath(base: str | os.PathLike, target: str | os.PathLike) -> bool:
    """target 是否位于 base 之内（防路径穿越；先 resolve 以解析符号链接）。"""
    base_path = Path(base).resolve()
    target_path = Path(target).resolve()
    return base_path == target_path or base_path in target_path.parents
