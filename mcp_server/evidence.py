"""确定性机器证据采集器：Git 现场快照、显式校验命令执行与证据新鲜度/完整性/稳定性核验。"""
from __future__ import annotations

import ctypes
import hashlib
import json
import os
import re
import signal
import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path
from typing import Callable

import state_store

_IGNORED_DIRS = {".git", ".agent-state", ".venv", "__pycache__", "node_modules", ".pytest_cache", ".mypy_cache"}
_GIT_EXCLUDE_STATE = [":(exclude).agent-state"]
_VALID_OVERALL_STATUSES = {"valid", "missing", "timeout", "failed", "unstable", "unavailable"}
_SCHEMA_VERSION = 1
_SHA256_RE = re.compile(r"^[0-9a-f]{64}$")


def _default_condense(raw: str, max_chars: int = 2000) -> str:
    text = raw.replace("\r\n", "\n").replace("\r", "\n").strip()
    if not text:
        return "（无输出）"
    if len(text) > max_chars:
        return text[-max_chars:] + "\n…（日志已截断）"
    return text


def _sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


_GIT_TIMEOUT = 30
_GIT_MAX_ATTEMPTS = 2
_GIT_RETRY_DELAY_S = 1.0


def _run_git(project: Path, args: list[str], timeout: int = _GIT_TIMEOUT) -> subprocess.CompletedProcess | None:
    for attempt in range(_GIT_MAX_ATTEMPTS):
        try:
            return subprocess.run(
                ["git", "-C", str(project), *args],
                capture_output=True,
                encoding="utf-8",
                errors="replace",
                timeout=timeout,
                check=False,
            )
        except (subprocess.TimeoutExpired, OSError):
            if attempt + 1 < _GIT_MAX_ATTEMPTS:
                time.sleep(_GIT_RETRY_DELAY_S)
    return None


def _run_git_bytes(project: Path, args: list[str], timeout: int = _GIT_TIMEOUT) -> subprocess.CompletedProcess | None:
    for attempt in range(_GIT_MAX_ATTEMPTS):
        try:
            return subprocess.run(
                ["git", "-C", str(project), *args],
                capture_output=True,
                timeout=timeout,
                check=False,
            )
        except (subprocess.TimeoutExpired, OSError):
            if attempt + 1 < _GIT_MAX_ATTEMPTS:
                time.sleep(_GIT_RETRY_DELAY_S)
    return None


def _run_git_bytes_essential(project: Path, args: list[str]) -> subprocess.CompletedProcess | None:
    result = None
    for attempt in range(_GIT_MAX_ATTEMPTS):
        result = _run_git_bytes(project, args)
        if result is not None and result.returncode == 0:
            return result
        if attempt + 1 < _GIT_MAX_ATTEMPTS:
            time.sleep(_GIT_RETRY_DELAY_S)
    return result


def _workspace_fingerprint_non_git(project: Path) -> str:
    """为非 Git 目录计算基于文件相对路径与内容哈希的工作区指纹（忽略 .agent-state 等目录）。"""
    h = hashlib.sha256()
    if not project.exists():
        return ""
    for p in sorted(project.rglob("*")):
        if not p.is_file():
            continue
        rel_parts = p.relative_to(project).parts
        if any(part in _IGNORED_DIRS for part in rel_parts):
            continue
        h.update(p.relative_to(project).as_posix().encode("utf-8"))
        h.update(b"\0")
        try:
            h.update(p.read_bytes())
        except OSError:
            h.update(b"<unreadable>")
        h.update(b"\n")
    return h.hexdigest()[:16]


def _list_submodule_paths(project: Path) -> tuple[bool, list[str], str]:
    """用 git config -z 完整读取 .gitmodules 中所有子模块路径（支持空格与中文，不受 quotepath 影响）。"""
    r = _run_git_bytes(project, ["config", "-z", "--file", ".gitmodules", "--get-regexp", r"^submodule\..*\.path$"])
    if r is None:
        return False, [], "读取 .gitmodules 超时或失败"
    if r.returncode == 1 and not r.stdout:
        return True, [], ""
    if r.returncode != 0:
        return False, [], "解析 .gitmodules 失败，无法确认子模块列表"
    paths: list[str] = []
    for entry in r.stdout.split(b"\0"):
        if not entry:
            continue
        if b"\n" in entry:
            _, raw_val = entry.split(b"\n", 1)
            val = raw_val.decode("utf-8", errors="surrogateescape")
            if val:
                paths.append(val)
    return True, paths, ""


def _check_submodules_clean(project: Path) -> str | None:
    """保守检查子模块：完整读取路径，再逐个校验初始化状态与工作区变化（保留完整路径）。"""
    if not (project / ".gitmodules").exists():
        return None
    ok, sub_paths, err = _list_submodule_paths(project)
    if not ok:
        return err
    if not sub_paths:
        return None

    dirty: list[str] = []
    for sub_path in sub_paths:
        st_sub = _run_git(project, ["submodule", "status", "--", sub_path])
        if st_sub is None or st_sub.returncode != 0 or not st_sub.stdout.strip():
            dirty.append(f"{sub_path}（状态无法确认）")
            continue
        prefix = st_sub.stdout.splitlines()[0][0]
        if prefix in ("-", "U"):
            dirty.append(f"{sub_path}（未初始化或冲突）")
            continue
        sub_dir = project / sub_path
        if not sub_dir.exists():
            dirty.append(f"{sub_path}（目录不存在）")
            continue
        work_r = _run_git(sub_dir, ["status", "--porcelain=v1"])
        if work_r is None or work_r.returncode != 0:
            dirty.append(f"{sub_path}（工作区状态采集失败）")
        elif work_r.stdout.strip():
            dirty.append(f"{sub_path}（存在未提交或未跟踪变更）")
    if dirty:
        return "检测到子模块存在未提交、未跟踪或无法确认的变化：" + "、".join(dirty)
    return None


def capture_git_snapshot(project: Path) -> dict:
    """快速、只读采集 Git 现场（统一排除 .agent-state，使用 -z 解析特殊文件名；区分无差异与采集失败）。"""
    rev = _run_git(project, ["rev-parse", "--short", "HEAD"])
    if rev is None or rev.returncode != 0:
        fp = _workspace_fingerprint_non_git(project)
        return {
            "ok": True,
            "error": "",
            "is_git": False,
            "branch": "",
            "head": "",
            "status": "",
            "diff_stat": "",
            "cached_stat": "",
            "fingerprint": fp,
            "markdown": f"（非 Git 仓库或尚无提交，工作区指纹：`{fp}`）",
        }

    head = rev.stdout.strip()
    branch_r = _run_git(project, ["rev-parse", "--abbrev-ref", "HEAD"])
    branch = branch_r.stdout.strip() if branch_r and branch_r.returncode == 0 else "unknown"
    status_r = _run_git(project, ["status", "--short", "--", ".", *_GIT_EXCLUDE_STATE])
    status = status_r.stdout.strip() if status_r and status_r.returncode == 0 else ""
    diff_stat_r = _run_git(project, ["diff", "--stat", "--", ".", *_GIT_EXCLUDE_STATE])
    diff_stat = diff_stat_r.stdout.strip() if diff_stat_r and diff_stat_r.returncode == 0 else ""
    cached_stat_r = _run_git(project, ["diff", "--cached", "--stat", "--", ".", *_GIT_EXCLUDE_STATE])
    cached_stat = cached_stat_r.stdout.strip() if cached_stat_r and cached_stat_r.returncode == 0 else ""

    sub_err = _check_submodules_clean(project)
    if sub_err:
        return {
            "ok": False,
            "error": sub_err,
            "is_git": True,
            "branch": branch,
            "head": head,
            "status": "",
            "diff_stat": "",
            "cached_stat": "",
            "fingerprint": "",
            "markdown": f"（{sub_err}）",
        }

    # 必要 Git 采集命令：任一失败/超时即标记 ok=False，绝不当成空差异放行
    porcelain_r = _run_git_bytes_essential(project, ["status", "--porcelain=v1", "-z", "--", ".", *_GIT_EXCLUDE_STATE])
    full_diff_r = _run_git_bytes_essential(project, ["diff", "--", ".", *_GIT_EXCLUDE_STATE])
    full_cached_r = _run_git_bytes_essential(project, ["diff", "--cached", "--", ".", *_GIT_EXCLUDE_STATE])
    untracked_r = _run_git_bytes_essential(
        project, ["ls-files", "--others", "--exclude-standard", "-z", "--", ".", *_GIT_EXCLUDE_STATE]
    )
    for label, res in (
        ("status --porcelain", porcelain_r),
        ("diff", full_diff_r),
        ("diff --cached", full_cached_r),
        ("ls-files --others", untracked_r),
    ):
        if res is None or res.returncode != 0:
            err = f"git {label} 采集失败（超时或非零退出）"
            return {
                "ok": False,
                "error": err,
                "is_git": True,
                "branch": branch,
                "head": head,
                "status": "",
                "diff_stat": "",
                "cached_stat": "",
                "fingerprint": "",
                "markdown": f"（{err}）",
            }

    h = hashlib.sha256()
    h.update(f"HEAD:{head}\n".encode("utf-8"))
    h.update(porcelain_r.stdout)
    h.update(b"\n--DIFF--\n")
    h.update(full_diff_r.stdout)
    h.update(b"\n--CACHED--\n")
    h.update(full_cached_r.stdout)
    h.update(b"\n--UNTRACKED--\n")
    raw_paths = [p for p in untracked_r.stdout.split(b"\0") if p]
    for raw_rel in sorted(raw_paths):
        rel = raw_rel.decode("utf-8", errors="surrogateescape")
        if rel.startswith(".agent-state/") or rel == ".agent-state":
            continue
        p = project / rel
        if p.is_file():
            h.update(raw_rel + b"\0")
            try:
                h.update(p.read_bytes())
            except OSError:
                return {
                    "ok": False,
                    "error": f"无法读取未跟踪文件：{rel}",
                    "is_git": True,
                    "branch": branch,
                    "head": head,
                    "status": "",
                    "diff_stat": "",
                    "cached_stat": "",
                    "fingerprint": "",
                    "markdown": f"（无法读取未跟踪文件：{rel}）",
                }
            h.update(b"\n")
    fingerprint = h.hexdigest()[:16]

    lines = [f"- 分支：`{branch}` | HEAD：`{head}` | 指纹：`{fingerprint}`"]
    lines.append(f"- 工作区变更：\n```text\n{status or '（干净）'}\n```")
    if diff_stat:
        lines.append(f"- 未暂存 diff --stat：\n```text\n{diff_stat}\n```")
    if cached_stat:
        lines.append(f"- 已暂存 diff --cached --stat：\n```text\n{cached_stat}\n```")
    return {
        "ok": True,
        "error": "",
        "is_git": True,
        "branch": branch,
        "head": head,
        "status": status,
        "diff_stat": diff_stat,
        "cached_stat": cached_stat,
        "fingerprint": fingerprint,
        "markdown": "\n".join(lines),
    }


_CREATE_SUSPENDED = 0x00000004
_TH32CS_SNAPTHREAD = 0x00000004
_THREAD_SUSPEND_RESUME = 0x0002


def _get_win32_kernel32():
    """配置显式 argtypes/restype 的 kernel32，避免 64 位句柄截断。"""
    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    k32.CreateJobObjectW.argtypes = [ctypes.c_void_p, ctypes.c_wchar_p]
    k32.CreateJobObjectW.restype = ctypes.c_void_p
    k32.SetInformationJobObject.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_void_p, ctypes.c_uint32]
    k32.SetInformationJobObject.restype = ctypes.c_int
    k32.AssignProcessToJobObject.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
    k32.AssignProcessToJobObject.restype = ctypes.c_int
    k32.TerminateJobObject.argtypes = [ctypes.c_void_p, ctypes.c_uint32]
    k32.TerminateJobObject.restype = ctypes.c_int
    k32.CloseHandle.argtypes = [ctypes.c_void_p]
    k32.CloseHandle.restype = ctypes.c_int
    k32.CreateToolhelp32Snapshot.argtypes = [ctypes.c_uint32, ctypes.c_uint32]
    k32.CreateToolhelp32Snapshot.restype = ctypes.c_void_p
    k32.Thread32First.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
    k32.Thread32First.restype = ctypes.c_int
    k32.Thread32Next.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
    k32.Thread32Next.restype = ctypes.c_int
    k32.OpenThread.argtypes = [ctypes.c_uint32, ctypes.c_int, ctypes.c_uint32]
    k32.OpenThread.restype = ctypes.c_void_p
    k32.ResumeThread.argtypes = [ctypes.c_void_p]
    k32.ResumeThread.restype = ctypes.c_uint32
    return k32


def _create_windows_job_for_proc(proc: subprocess.Popen) -> tuple[int | None, str]:
    """Windows 下创建 Job Object 并绑定挂起进程（KILL_ON_JOB_CLOSE），返回 (job_handle, error)。"""
    if sys.platform != "win32":
        return None, ""
    try:
        k32 = _get_win32_kernel32()
        hjob = k32.CreateJobObjectW(None, None)
        if not hjob:
            return None, f"CreateJobObjectW 失败（err={ctypes.get_last_error()}）"

        class _JOBOBJECT_BASIC_LIMIT_INFORMATION(ctypes.Structure):
            _fields_ = [
                ("PerProcessUserTimeLimit", ctypes.c_int64),
                ("PerJobUserTimeLimit", ctypes.c_int64),
                ("LimitFlags", ctypes.c_uint32),
                ("MinimumWorkingSetSize", ctypes.c_size_t),
                ("MaximumWorkingSetSize", ctypes.c_size_t),
                ("ActiveProcessLimit", ctypes.c_uint32),
                ("Affinity", ctypes.c_size_t),
                ("PriorityClass", ctypes.c_uint32),
                ("SchedulingClass", ctypes.c_uint32),
            ]

        class _IO_COUNTERS(ctypes.Structure):
            _fields_ = [(n, ctypes.c_uint64) for n in (
                "ReadOperationCount", "WriteOperationCount", "OtherOperationCount",
                "ReadTransferCount", "WriteTransferCount", "OtherTransferCount",
            )]

        class _JOBOBJECT_EXTENDED_LIMIT_INFORMATION(ctypes.Structure):
            _fields_ = [
                ("BasicLimitInformation", _JOBOBJECT_BASIC_LIMIT_INFORMATION),
                ("IoInfo", _IO_COUNTERS),
                ("ProcessMemoryLimit", ctypes.c_size_t),
                ("JobMemoryLimit", ctypes.c_size_t),
                ("PeakProcessMemoryUsed", ctypes.c_size_t),
                ("PeakJobMemoryUsed", ctypes.c_size_t),
            ]

        info = _JOBOBJECT_EXTENDED_LIMIT_INFORMATION()
        info.BasicLimitInformation.LimitFlags = 0x00002000  # JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
        if not k32.SetInformationJobObject(hjob, 9, ctypes.byref(info), ctypes.sizeof(info)):
            err = ctypes.get_last_error()
            k32.CloseHandle(hjob)
            return None, f"SetInformationJobObject 失败（err={err}）"
        if not k32.AssignProcessToJobObject(hjob, int(proc._handle)):
            err = ctypes.get_last_error()
            k32.CloseHandle(hjob)
            return None, f"AssignProcessToJobObject 失败（err={err}）"
        return int(hjob), ""
    except Exception as exc:
        return None, f"Job Object 绑定异常：{exc}"


def _resume_windows_process(pid: int) -> tuple[bool, str]:
    """恢复挂起创建的 Windows 进程主线程。"""
    if sys.platform != "win32":
        return True, ""
    try:
        k32 = _get_win32_kernel32()
        snap = k32.CreateToolhelp32Snapshot(_TH32CS_SNAPTHREAD, 0)
        if not snap or snap == ctypes.c_void_p(-1).value:
            return False, f"CreateToolhelp32Snapshot 失败（err={ctypes.get_last_error()}）"

        class _THREADENTRY32(ctypes.Structure):
            _fields_ = [
                ("dwSize", ctypes.c_uint32),
                ("cntUsage", ctypes.c_uint32),
                ("th32ThreadID", ctypes.c_uint32),
                ("th32OwnerProcessID", ctypes.c_uint32),
                ("tpBasePri", ctypes.c_long),
                ("tpDeltaPri", ctypes.c_long),
                ("dwFlags", ctypes.c_uint32),
            ]

        resumed = 0
        try:
            te = _THREADENTRY32()
            te.dwSize = ctypes.sizeof(_THREADENTRY32)
            if k32.Thread32First(snap, ctypes.byref(te)):
                while True:
                    if te.th32OwnerProcessID == pid:
                        hth = k32.OpenThread(_THREAD_SUSPEND_RESUME, 0, te.th32ThreadID)
                        if hth:
                            try:
                                if k32.ResumeThread(hth) != 0xFFFFFFFF:
                                    resumed += 1
                            finally:
                                k32.CloseHandle(hth)
                    if not k32.Thread32Next(snap, ctypes.byref(te)):
                        break
        finally:
            k32.CloseHandle(snap)
        if resumed == 0:
            return False, f"未找到可恢复的进程线程（pid={pid}）"
        return True, ""
    except Exception as exc:
        return False, f"恢复挂起进程异常：{exc}"


def _close_windows_job(job_handle: int) -> None:
    """由 _run_single_check 单一 finally 调用，关闭有效 Job 句柄。"""
    if sys.platform == "win32" and job_handle:
        try:
            _get_win32_kernel32().CloseHandle(job_handle)
        except Exception:
            pass


def _terminate_process_tree(proc: subprocess.Popen, job_handle: int | None = None) -> dict:
    """跨平台终止命令及其全部子进程树（不负责关闭 job_handle），返回 {ok, error, cleanup_elapsed}。"""
    t0 = time.monotonic()
    errors: list[str] = []

    if sys.platform == "win32":
        job_killed = False
        if job_handle:
            try:
                ok_term = _get_win32_kernel32().TerminateJobObject(job_handle, 1)
                if ok_term:
                    job_killed = True
                else:
                    errors.append(f"TerminateJobObject 失败（err={ctypes.get_last_error()}）")
            except Exception as exc:
                errors.append(f"TerminateJobObject 异常：{exc}")

        if not job_killed:
            try:
                tk = subprocess.run(
                    ["taskkill", "/F", "/T", "/PID", str(proc.pid)],
                    capture_output=True,
                    encoding="utf-8",
                    errors="replace",
                    timeout=10,
                    check=False,
                )
                if tk.returncode not in (0, 128):
                    detail = (tk.stderr or tk.stdout or "").strip()[:200]
                    errors.append(f"taskkill 退出码 {tk.returncode}（{detail or '未知错误'}）")
            except subprocess.TimeoutExpired:
                errors.append("taskkill 清理命令超时（10s）")
            except OSError as exc:
                errors.append(f"taskkill 执行失败：{exc}")
    else:
        try:
            os.killpg(proc.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
        except OSError as exc:
            errors.append(f"os.killpg 失败：{exc}")

    try:
        proc.communicate(timeout=5)
    except subprocess.TimeoutExpired:
        errors.append("等待进程退出超时（5s）")
    except OSError as exc:
        errors.append(f"等待进程退出异常：{exc}")

    return {
        "ok": len(errors) == 0,
        "error": "；".join(errors),
        "cleanup_elapsed": round(time.monotonic() - t0, 2),
    }


def _run_single_check(
    cwd: Path,
    cmd: str,
    timeout: int = 60,
    is_dangerous_fn: Callable[[str], str | None] | None = None,
    condense_fn: Callable[[str], str] | None = None,
) -> dict:
    condense = condense_fn or _default_condense
    if is_dangerous_fn is not None:
        danger = is_dangerous_fn(cmd)
        if danger:
            return {
                "cmd": cmd,
                "cwd": str(cwd),
                "status": "BLOCKED",
                "returncode": -1,
                "elapsed": 0.0,
                "output": f"命令疑似高危操作（{danger}），已拒绝执行。",
            }

    t0 = time.monotonic()
    popen_kwargs: dict = {
        "cwd": str(cwd),
        "shell": True,
        "stdout": subprocess.PIPE,
        "stderr": subprocess.PIPE,
        "encoding": "utf-8",
        "errors": "replace",
    }
    if sys.platform == "win32":
        popen_kwargs["creationflags"] = subprocess.CREATE_NEW_PROCESS_GROUP | _CREATE_SUSPENDED
    else:
        popen_kwargs["start_new_session"] = True

    try:
        proc = subprocess.Popen(cmd, **popen_kwargs)
    except OSError as exc:
        return {
            "cmd": cmd,
            "cwd": str(cwd),
            "status": "ERROR",
            "returncode": -1,
            "elapsed": round(time.monotonic() - t0, 2),
            "output": f"执行失败：{exc}",
        }

    job_handle: int | None = None
    try:
        if sys.platform == "win32":
            job_handle, bind_err = _create_windows_job_for_proc(proc)
            if bind_err:
                cleanup = _terminate_process_tree(proc, job_handle=None)
                if cleanup["ok"]:
                    msg = (
                        f"Job Object 绑定失败，已终止未受控命令：{bind_err}"
                        f"（清理耗时 {cleanup['cleanup_elapsed']}s）"
                    )
                else:
                    msg = (
                        f"Job Object 绑定失败（{bind_err}），且无法确认进程已退出"
                        f"（清理耗时 {cleanup['cleanup_elapsed']}s；清理诊断：{cleanup['error']}）"
                    )
                return {
                    "cmd": cmd,
                    "cwd": str(cwd),
                    "status": "ERROR",
                    "returncode": -1,
                    "elapsed": round(time.monotonic() - t0, 2),
                    "cleanup_ok": cleanup["ok"],
                    "cleanup_error": cleanup["error"],
                    "cleanup_elapsed": cleanup["cleanup_elapsed"],
                    "output": msg,
                }
            if job_handle is not None:
                ok_res, res_err = _resume_windows_process(proc.pid)
                if not ok_res:
                    cleanup = _terminate_process_tree(proc, job_handle=job_handle)
                    if cleanup["ok"]:
                        msg = (
                            f"恢复挂起进程失败，已终止：{res_err}"
                            f"（清理耗时 {cleanup['cleanup_elapsed']}s）"
                        )
                    else:
                        msg = (
                            f"恢复挂起进程失败（{res_err}），且无法确认进程已退出"
                            f"（清理耗时 {cleanup['cleanup_elapsed']}s；清理诊断：{cleanup['error']}）"
                        )
                    return {
                        "cmd": cmd,
                        "cwd": str(cwd),
                        "status": "ERROR",
                        "returncode": -1,
                        "elapsed": round(time.monotonic() - t0, 2),
                        "cleanup_ok": cleanup["ok"],
                        "cleanup_error": cleanup["error"],
                        "cleanup_elapsed": cleanup["cleanup_elapsed"],
                        "output": msg,
                    }

        try:
            stdout, stderr = proc.communicate(timeout=timeout)
        except subprocess.TimeoutExpired:
            cleanup = _terminate_process_tree(proc, job_handle=job_handle)
            if cleanup["ok"]:
                msg = f"命令执行超时（{timeout} 秒），已终止父子进程树（清理耗时 {cleanup['cleanup_elapsed']}s），不能算通过"
            else:
                msg = (
                    f"命令执行超时（{timeout} 秒），无法确认子进程已终止"
                    f"（清理耗时 {cleanup['cleanup_elapsed']}s；诊断：{cleanup['error']}），不能算通过"
                )
            return {
                "cmd": cmd,
                "cwd": str(cwd),
                "status": "TIMEOUT",
                "returncode": -1,
                "elapsed": round(time.monotonic() - t0, 2),
                "cleanup_ok": cleanup["ok"],
                "cleanup_error": cleanup["error"],
                "cleanup_elapsed": cleanup["cleanup_elapsed"],
                "output": msg,
            }

        elapsed = round(time.monotonic() - t0, 2)
        raw = (stdout or "") + ("\n" + stderr if stderr else "")
        return {
            "cmd": cmd,
            "cwd": str(cwd),
            "status": "PASS" if proc.returncode == 0 else "FAIL",
            "returncode": proc.returncode,
            "elapsed": elapsed,
            "output": condense(raw),
        }
    finally:
        if job_handle is not None:
            _close_windows_job(job_handle)


def _compute_overall_status(results: list[dict], stable: bool) -> str:
    """汇总检查状态：缺少证据 / 超时 / 失败 / 执行期间现场变化 分别标记，均不能算通过。"""
    if not results:
        return "missing"
    statuses = {r["status"] for r in results}
    if "TIMEOUT" in statuses:
        return "timeout"
    if statuses & {"FAIL", "BLOCKED", "ERROR"}:
        return "failed"
    if not stable:
        return "unstable"
    return "valid"


def collect_evidence(
    project: Path,
    state_dir: Path,
    checks: list[str] | None = None,
    cwd: str = "",
    timeout: int = 60,
    is_dangerous_fn: Callable[[str], str | None] | None = None,
    condense_fn: Callable[[str], str] | None = None,
) -> str:
    """显式执行校验命令，前后分别采指纹；现场变化时标记 unstable，写入 EVIDENCE.md + EVIDENCE.json。"""
    stamp = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    before_snap = capture_git_snapshot(project)
    work_dir = (project / cwd).resolve() if cwd else project.resolve()

    cmd_list = [c.strip() for c in (checks or []) if c and c.strip()]
    results = [
        _run_single_check(
            work_dir,
            cmd,
            timeout=timeout,
            is_dangerous_fn=is_dangerous_fn,
            condense_fn=condense_fn,
        )
        for cmd in cmd_list
    ]
    after_snap = capture_git_snapshot(project)
    snap_ok = bool(before_snap.get("ok") and after_snap.get("ok"))
    stable = (
        snap_ok
        and before_snap["head"] == after_snap["head"]
        and before_snap["fingerprint"] == after_snap["fingerprint"]
    )
    overall = "unavailable" if not snap_ok else _compute_overall_status(results, stable=stable)

    meta = {
        "schema_version": 1,
        "collected_at": stamp,
        "overall_status": overall,
        "cwd": str(work_dir),
        "is_git": after_snap["is_git"],
        "branch": after_snap["branch"],
        "head": after_snap["head"],
        "fingerprint": after_snap["fingerprint"],
        "before_fingerprint": before_snap["fingerprint"],
        "after_fingerprint": after_snap["fingerprint"],
        "stable": stable,
        "checks": [
            {
                "cmd": r["cmd"],
                "cwd": r["cwd"],
                "status": r["status"],
                "returncode": r["returncode"],
                "elapsed": r["elapsed"],
            }
            for r in results
        ],
    }

    lines = [
        "# 客观证据（EVIDENCE）",
        f"> 采集时间：{stamp} | 状态：`{overall}`" + (f" | HEAD：`{after_snap['head']}`" if after_snap["head"] else ""),
        "",
        "## Git 现场",
        after_snap["markdown"],
        "",
    ]
    if not stable:
        lines.append(
            f"> ⚠️ 检查执行期间代码现场发生变化（执行前指纹 `{before_snap['fingerprint']}` → 执行后指纹 `{after_snap['fingerprint']}`），"
            "本次结果标为 `unstable`，请在稳定代码版本上重新执行 `collect_evidence`。"
        )
        lines.append("")
    lines.append("## 检查结果")
    if not results:
        lines.append("（未执行检查命令：状态为 `missing`，请显式传入 `checks` 运行项目校验）")
    else:
        for r in results:
            lines.append(
                f"### [{r['status']}] `{r['cmd']}`（目录：`{r['cwd']}`，退出码 {r['returncode']}，耗时 {r['elapsed']}s）"
            )
            lines.append("```text")
            lines.append(r["output"])
            lines.append("```")
            lines.append("")

    content = "\n".join(lines).rstrip("\n") + "\n"
    meta["evidence_sha256"] = _sha256_bytes(content.encode("utf-8"))
    state_store.atomic_write_text(state_dir / "EVIDENCE.md", content)
    state_store.atomic_write_text(
        state_dir / "EVIDENCE.json",
        json.dumps(meta, ensure_ascii=False, indent=2) + "\n",
    )
    return content


def _validate_meta_schema(meta: object) -> tuple[bool, str]:
    """严格校验 EVIDENCE.json 元数据结构、schema_version 与稳定性字段。"""
    if not isinstance(meta, dict):
        return False, "EVIDENCE.json 根节点必须为对象"
    sv = meta.get("schema_version")
    if type(sv) is not int or sv != _SCHEMA_VERSION:
        return False, f"不支持的 schema_version：{sv!r}（仅支持 {_SCHEMA_VERSION}）"
    overall = meta.get("overall_status")
    if not isinstance(overall, str) or overall not in _VALID_OVERALL_STATUSES:
        return False, f"未知或无效的 overall_status：{overall!r}"
    sha = meta.get("evidence_sha256")
    if not isinstance(sha, str) or not _SHA256_RE.match(sha):
        return False, "缺少或无效的 evidence_sha256 摘要"
    fp = meta.get("fingerprint")
    if not isinstance(fp, str) or (overall != "unavailable" and not fp.strip()):
        return False, "缺少或无效的 fingerprint 指纹"
    before_fp = meta.get("before_fingerprint")
    after_fp = meta.get("after_fingerprint")
    if not isinstance(before_fp, str) or not isinstance(after_fp, str):
        return False, "缺少或无效的 before_fingerprint/after_fingerprint"
    stable = meta.get("stable")
    if not isinstance(stable, bool):
        return False, "缺少或无效的 stable 字段"
    head = meta.get("head")
    if not isinstance(head, str):
        return False, "head 字段类型错误"
    checks = meta.get("checks")
    if not isinstance(checks, list):
        return False, "checks 字段必须为列表"
    for item in checks:
        if not isinstance(item, dict):
            return False, "checks 元素必须为对象"
        if not isinstance(item.get("status"), str) or not isinstance(item.get("returncode"), int):
            return False, "checks 元素缺少合法的 status/returncode"
    return True, ""


def verify_evidence_freshness(
    project: Path,
    state_dir: Path,
    write_missing_stub: bool = True,
) -> tuple[str, str]:
    """核验 EVIDENCE.json 结构、完整性、稳定性、检查记录与当前代码一致性。

    返回 (status, detail)，status 枚举：valid / missing / stale / timeout / failed / unstable / unavailable / tampered / corrupted。
    """
    git_snap = capture_git_snapshot(project)
    if not git_snap.get("ok", True):
        return "unavailable", f"Git 现场采集失败（{git_snap.get('error', '未知错误')}），禁止审批通过"

    meta_file = state_dir / "EVIDENCE.json"
    md_file = state_dir / "EVIDENCE.md"
    if not meta_file.exists():
        if write_missing_stub:
            stamp = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
            md = (
                "# 客观证据（EVIDENCE）\n"
                f"> 采集时间：{stamp} | 状态：`missing`（仅采集 Git 现场，尚未执行校验命令）\n\n"
                f"## Git 现场\n{git_snap['markdown']}\n"
            )
            state_store.atomic_write_text(md_file, md)
        return "missing", "缺少校验命令证据（仅采集了 Git 现场，请先调用 collect_evidence）"

    try:
        meta = json.loads(meta_file.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return "corrupted", "EVIDENCE.json 损坏或无法解析，请重新调用 collect_evidence"

    ok, err = _validate_meta_schema(meta)
    if not ok:
        return "corrupted", f"证据元数据异常（{err}），请重新调用 collect_evidence"

    expected_sha = meta["evidence_sha256"]
    try:
        if not md_file.exists() or _sha256_bytes(md_file.read_bytes()) != expected_sha:
            return "tampered", "EVIDENCE.md 与元数据摘要不一致（疑似被手工修改），请重新调用 collect_evidence"
    except OSError:
        return "corrupted", "无法读取 EVIDENCE.md，请重新调用 collect_evidence"

    overall = meta["overall_status"]
    if overall in ("missing", "timeout", "failed", "unstable", "unavailable"):
        labels = {
            "missing": "缺少校验命令证据",
            "timeout": "存在超时的检查命令（不能算通过）",
            "failed": "存在失败或被拦截的检查命令（不能算通过）",
            "unstable": "检查执行期间代码现场发生变化（不能算通过），请在稳定代码上重新执行 collect_evidence",
            "unavailable": "采集期间 Git 现场不可用（不能算通过），请修复环境后重新执行 collect_evidence",
        }
        return overall, labels[overall]

    # overall == "valid"：必须 stable=True、前后与最终指纹一致、且 checks 非空全 PASS
    if not meta["stable"] or not (
        meta["before_fingerprint"] == meta["after_fingerprint"] == meta["fingerprint"]
    ):
        return "corrupted", "证据标记为 valid 但稳定性/前后指纹不一致，请重新调用 collect_evidence"
    checks = meta["checks"]
    if not checks:
        return "corrupted", "证据标记为 valid 但 checks 为空，请重新调用 collect_evidence"
    if not all(c["status"] == "PASS" and c["returncode"] == 0 for c in checks):
        return "corrupted", "证据标记为 valid 但存在非 PASS 检查记录，请重新调用 collect_evidence"

    if meta["head"] != git_snap["head"] or meta["fingerprint"] != git_snap["fingerprint"]:
        return "stale", f"证据已过期（证据指纹={meta['fingerprint']}，当前指纹={git_snap['fingerprint']}）"

    return "valid", "证据有效且与当前代码一致"
