# -*- coding: utf-8 -*-
"""
single_instance.py — JDrop V4.7.2 跨版本互斥与旧实例清理逻辑

依据开发规范第 12 章与 docs/模块接口契约.md 第 4 节实现：
- 跨版本固定名称的 Windows 命名互斥锁；同版再次运行走唤起流程，不终止同版/高版。
- 进程身份综合 PE ProductName / 版本 / 可执行路径 / 历史发行包指纹 / 父子关系核验；
  文件名、端口、IP 单独均不足以判定。
- 先请求正常退出（默认 5 秒），超时才终止核验通过的旧实例；终止前重新核验
  PID + 创建时间，防止 PID 复用误杀。
- 不误杀 python.exe、其他 PyInstaller 应用或其他用户进程；PyInstaller 单文件
  父子进程视为同一逻辑实例，自身启动器不计为旧版。
- 本模块只提供逻辑，不内置 Tk 弹窗（弹窗由集成代理用玻璃组件实现）。

版本：V4.7.2
署名：小囧同学
"""

from __future__ import annotations

import ctypes
import os
import socket
import sys
import time
import json
import fnmatch
import re
from functools import lru_cache
from ctypes import wintypes
from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional

# ---------------------------------------------------------------------------
# 常量
# ---------------------------------------------------------------------------

APP_MUTEX_NAME = "Global\\LAN_Drop_XiaoJiong_SingleInstance"
AUMID = "XiaoJiong.LANDrop"

PRODUCT_NAME = "JDrop"
# 更名过渡期：新旧两个产品名都视为本产品（V4.6.8 起更名，旧名进程照样核验/强杀）
PRODUCT_NAMES = ("JDrop", "JDrop局域网传输", "视频局域网传输助手")
LEGACY_PRODUCT_NAME = "视频局域网传输助手"
AUTHOR = "小囧同学"
CURRENT_VERSION = "5.3.1.0"

# V4.7.1（V47-03）：短产品名 "JDrop" 不得再用子串匹配兜底，否则任何路径含
# "JDrop" 的第三方进程（JDropHelper.exe、D:\JDrop_fork\build\x.exe）都会被误杀。
# 兜底改为「产品专属长名子串」或「发行包文件名形态」二者之一：
#   1) 长名（>=8 字符）本身唯一，子串匹配安全；
#   2) 短名 JDrop 只接受发行包命名形态 <前缀>_V<版本>[...].exe，
#      例如 JDrop（原局域网传输助手）_V4.7.1.exe / JDrop_V4.6.exe。
_SHORT_PRODUCT_TOKENS = ("JDrop",)
_LONG_PRODUCT_TOKENS = tuple(n for n in PRODUCT_NAMES if n not in _SHORT_PRODUCT_TOKENS)
_RELEASE_NAME_RE = re.compile(
    r"^JDrop[^\\/]*?_V\d+(?:\.\d+)*(?:_[A-Za-z0-9]+)*\.exe$", re.IGNORECASE)
# V4.8.3：安装版形态——安装目录内固定名 JDrop.exe（PE ProductName/Company 仍需核验，
# 文件名兜底仅在前两者缺失时生效，且要求路径含安装目录名，避免误杀第三方同名文件）。
_INSTALLED_NAME_RE = re.compile(r"^JDrop\.exe$", re.IGNORECASE)
INSTALL_DIR_TOKEN = "jdropanzhuang"

# 通用解释器进程名：任何情况下都不得作为本产品旧实例处理
_INTERPRETER_NAMES = {
    "python.exe", "pythonw.exe", "python3.exe", "python3w.exe",
    "python3.13.exe", "python3.13w.exe", "py.exe", "pyw.exe",
}

# 历史发行包内置识别清单（V4.1.0 / V4.0.2 基线）。
# 字段：version / product_name / company_name / exe_name_contains / sha256 / note。
_BUILTIN_MANIFEST: list[dict] = [
    {
        "version": "4.1.0.0",
        "product_name": LEGACY_PRODUCT_NAME,
        "company_name": AUTHOR,
        "exe_name_contains": "视频局域网传输助手",
        "sha256": "ce4520b6cb668b2b7f26f73bd660ddab3f8cbea4ead5f14588140ca0df38923d",
        "note": "V4.1.0 基线发行包",
    },
    {
        "version": "4.0.2.0",
        "product_name": LEGACY_PRODUCT_NAME,
        "company_name": AUTHOR,
        "exe_name_contains": "视频局域网传输助手",
        "sha256": "fc1ae96b5ef86fab3b3b3c39facca2f96efe36a2eee5c0d140e3701c08eee014",
        "note": "V4.0.2 历史发行包",
    },
    # V4.8.2：补 V4.8.1 发行包指纹
    {
        "version": "4.8.1.0",
        "product_name": PRODUCT_NAME,
        "company_name": AUTHOR,
        "exe_name_contains": "JDrop",
        "sha256": "a41e9830d729baadbdeb3c149d3332f7579dab2295dc96f0ba44ceed39da8c12",
        "note": "V4.8.1 便携发行包（体积优化版）",
    },
    # V4.8.1：补 V4.8.0 发行包指纹
    {
        "version": "4.8.0.0",
        "product_name": PRODUCT_NAME,
        "company_name": AUTHOR,
        "exe_name_contains": "JDrop",
        "sha256": "d1d2f5749cc8503d97eeb6434060a0562c35e8482775851cdec33de1c4568728",
        "note": "V4.8.0 便携发行包（纯 PySide6 架构重构版）",
    },
    # V4.8.0：补 V4.7.3 发行包指纹
    {
        "version": "4.7.3.0",
        "product_name": PRODUCT_NAME,
        "company_name": AUTHOR,
        "exe_name_contains": "JDrop",
        "sha256": "225e146a7bfacdd9b00947ef5d47bdd464268fe16dbccddded2f26dd9efb23fc",
        "note": "V4.7.3 便携发行包（PySide6 UI 修复版，含 Tk 运行时）",
    },
    # V4.7.3：补 V4.7.2 发行包指纹
    {
        "version": "4.7.2.0",
        "product_name": PRODUCT_NAME,
        "company_name": AUTHOR,
        "exe_name_contains": "JDrop",
        "sha256": "7d7ef1bf60499307cf2fd1dd89c5a60344ce3bd30f9c3095b582e6bbe3ca0483",
        "note": "V4.7.2 便携发行包（PySide6 首版）",
    },
    # V4.7.2：补 V4.7.1 发行包指纹
    {
        "version": "4.7.1.0",
        "product_name": PRODUCT_NAME,
        "company_name": AUTHOR,
        "exe_name_contains": "JDrop",
        "sha256": "c8f2c81f751264b12de4ad3a4dbe72ee764fbd46ae20f7af9f1e554e3800e7af",
        "note": "V4.7.1 便携发行包",
    },
    # V4.7.1：补 V4.7 发行包指纹
    {
        "version": "4.7.0.0",
        "product_name": PRODUCT_NAME,
        "company_name": AUTHOR,
        "exe_name_contains": "JDrop",
        "sha256": "6354c5069b1c75a7e05ffff5e58a55db5b167943a0dd5e68225445ab6883deb9",
        "note": "V4.7 便携发行包",
    },
    # V4.7（D14）：补 4.6.10 / 4.6.11 发行包指纹，强杀识别不再依赖 PE 元数据
    {
        "version": "4.6.11.0",
        "product_name": "JDrop局域网传输",
        "company_name": AUTHOR,
        "exe_name_contains": "JDrop局域网传输",
        "sha256": "937c1188a76fbdd43712288d51efa9aa9c935bd02db93f6872b58ef7bdaf3d27",
        "note": "V4.6.11 便携发行包",
    },
    {
        "version": "4.6.10.0",
        "product_name": "JDrop局域网传输",
        "company_name": AUTHOR,
        "exe_name_contains": "JDrop局域网传输",
        "sha256": "f44dc23c5c8ce0a845d529e35ff96118da23c93ccf84834800b77fd3283a256c",
        "note": "V4.6.10 便携发行包",
    },
]


# ---------------------------------------------------------------------------
# 数据结构
# ---------------------------------------------------------------------------

@dataclass
class ProcessInfo:
    pid: int
    name: str
    product_name: str
    version: str
    exe_path: str
    create_time: float
    is_self_bundle: bool = False
    extra: dict = field(default_factory=dict)


# ---------------------------------------------------------------------------
# 版本解析
# ---------------------------------------------------------------------------

def _version_tuple(version: str) -> tuple[int, ...]:
    """把 ``"4.1.0.0"`` 解析为 ``(4, 1, 0, 0)``；不可解析返回空元组。"""
    if not version:
        return ()
    parts: list[int] = []
    for chunk in str(version).strip().split("."):
        digits = "".join(ch for ch in chunk if ch.isdigit())
        if not digits:
            return ()
        parts.append(int(digits))
    return tuple(parts)


def _version_lt(a: str, b: str) -> bool:
    ta, tb = _version_tuple(a), _version_tuple(b)
    if not ta or not tb:
        return False
    return ta < tb


def _version_eq(a: str, b: str) -> bool:
    return _version_tuple(a) == _version_tuple(b)


# ---------------------------------------------------------------------------
# 历史发行包清单
# ---------------------------------------------------------------------------

def _manifest_file_path() -> Optional[Path]:
    """清单 JSON 路径：环境变量优先，其次工程根目录；不存在时容错返回 None。"""
    env = os.environ.get("LANDROP_RELEASE_MANIFEST")
    if env:
        return Path(env)
    return Path(__file__).resolve().parent.parent / "release_manifest.json"


def load_release_manifest() -> list[dict]:
    """
    读取历史发行包识别清单（路径 / 指纹 / 版本）。

    内置基线清单始终生效；外部 JSON 存在且可解析时追加/覆盖；路径不存在或
    内容损坏时静默回退到内置清单，不抛异常。
    """
    entries: list[dict] = [dict(e) for e in _BUILTIN_MANIFEST]
    path = _manifest_file_path()
    if path is None or not path.exists():
        return entries
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        if isinstance(data, list):
            for item in data:
                if isinstance(item, dict):
                    entries.append(item)
    except (OSError, ValueError, UnicodeDecodeError):
        return entries
    return entries


@lru_cache(maxsize=128)
def _file_digest(path: str, size: int, modified_ns: int) -> str:
    import hashlib
    with open(path, "rb") as binary:
        return hashlib.file_digest(binary, "sha256").hexdigest()


def _manifest_path_hit(entry: dict, exe_path: str) -> bool:
    """SHA256 fallback for known releases without complete version metadata."""
    sha = str(entry.get("sha256", "")).lower()
    if not sha or not exe_path:
        return False
    try:
        info = os.stat(exe_path)
        return _file_digest(exe_path, info.st_size, info.st_mtime_ns) == sha
    except OSError:
        return False


def _match_manifest(proc: ProcessInfo) -> Optional[dict]:
    """返回与该进程匹配的清单条目；无匹配返回 None。"""
    for entry in load_release_manifest():
        # 旧包元数据缺失时版本字段为空，版本核验让位给路径/指纹佐证
        version_ok = (
            not entry.get("version")
            or not proc.version
            or _version_eq(proc.version, str(entry["version"]))
        )
        if version_ok and _manifest_path_hit(entry, proc.exe_path):
            return entry
    return None


# ---------------------------------------------------------------------------
# PE 元数据读取（容错，失败返回空字段）
# ---------------------------------------------------------------------------

def _read_pe_metadata(exe_path: str) -> dict[str, str]:
    """读取 PE ProductName / FileVersion / CompanyName；任何失败返回空串。"""
    meta = {"product_name": "", "version": "", "company_name": ""}
    if not exe_path or not os.path.exists(exe_path):
        return meta
    try:
        version_dll = ctypes.windll.version
        size = version_dll.GetFileVersionInfoSizeW(exe_path, None)
        if not size:
            return meta
        buf = ctypes.create_string_buffer(size)
        if not version_dll.GetFileVersionInfoW(exe_path, 0, size, buf):
            return meta

        def _query(key: str) -> str:
            ptr = ctypes.c_void_p()
            length = wintypes.UINT()
            for lang in ("\\StringFileInfo\\080404B0\\", "\\StringFileInfo\\040904B0\\"):
                if version_dll.VerQueryValueW(buf, lang + key, ctypes.byref(ptr),
                                             ctypes.byref(length)) and ptr.value:
                    return ctypes.wstring_at(ptr.value)
            return ""

        meta["product_name"] = _query("ProductName")
        meta["version"] = _query("FileVersion")
        meta["company_name"] = _query("CompanyName")
    except Exception:
        return meta
    return meta


# ---------------------------------------------------------------------------
# 进程枚举（内部钩子，测试可替换）
# ---------------------------------------------------------------------------

def _enumerate_processes() -> list[ProcessInfo]:
    """枚举本机进程并读取 PE 元数据；单个进程失败跳过，整体不抛。"""
    if sys.platform != "win32":
        return []

    k32 = ctypes.windll.kernel32
    TH32CS_SNAPPROCESS = 0x00000002
    PROCESS_QUERY_LIMITED_INFORMATION = 0x1000

    class PROCESSENTRY32W(ctypes.Structure):
        _fields_ = [
            ("dwSize", wintypes.DWORD),
            ("cntUsage", wintypes.DWORD),
            ("th32ProcessID", wintypes.DWORD),
            ("th32DefaultHeapID", ctypes.POINTER(ctypes.c_ulong)),
            ("th32ModuleID", wintypes.DWORD),
            ("cntThreads", wintypes.DWORD),
            ("th32ParentProcessID", wintypes.DWORD),
            ("pcPriClassBase", ctypes.c_long),
            ("dwFlags", wintypes.DWORD),
            ("szExeFile", ctypes.c_wchar * 260),
        ]

    k32.CreateToolhelp32Snapshot.argtypes = (wintypes.DWORD, wintypes.DWORD)
    k32.CreateToolhelp32Snapshot.restype = wintypes.HANDLE
    k32.OpenProcess.argtypes = (wintypes.DWORD, wintypes.BOOL, wintypes.DWORD)
    k32.OpenProcess.restype = wintypes.HANDLE
    k32.CloseHandle.argtypes = (wintypes.HANDLE,)
    k32.Process32FirstW.argtypes = (wintypes.HANDLE, ctypes.POINTER(PROCESSENTRY32W))
    k32.Process32NextW.argtypes = k32.Process32FirstW.argtypes
    k32.QueryFullProcessImageNameW.argtypes = (
        wintypes.HANDLE, wintypes.DWORD, wintypes.LPWSTR, ctypes.POINTER(wintypes.DWORD))
    k32.GetProcessTimes.argtypes = (wintypes.HANDLE,) + (ctypes.POINTER(wintypes.FILETIME),) * 4
    snapshot = k32.CreateToolhelp32Snapshot(TH32CS_SNAPPROCESS, 0)
    if snapshot == ctypes.c_void_p(-1).value or snapshot is None:
        return []

    result: list[ProcessInfo] = []
    entry = PROCESSENTRY32W()
    entry.dwSize = ctypes.sizeof(PROCESSENTRY32W)

    my_pid = os.getpid()
    self_exe = (sys.executable or "").lower()

    def _create_time(pid: int) -> float:
        handle = k32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
        if not handle:
            return 0.0
        try:
            creation = wintypes.FILETIME()
            exit_t = wintypes.FILETIME()
            kernel = wintypes.FILETIME()
            user = wintypes.FILETIME()
            if k32.GetProcessTimes(handle, ctypes.byref(creation),
                                   ctypes.byref(exit_t), ctypes.byref(kernel),
                                   ctypes.byref(user)):
                ticks = (creation.dwHighDateTime << 32) | creation.dwLowDateTime
                return (ticks - 116444736000000000) / 10_000_000
        except Exception:
            return 0.0
        finally:
            k32.CloseHandle(handle)
        return 0.0

    def _exe_path(pid: int) -> str:
        handle = k32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
        if not handle:
            return ""
        try:
            buf = ctypes.create_unicode_buffer(1024)
            size = wintypes.DWORD(1024)
            if k32.QueryFullProcessImageNameW(handle, 0, buf, ctypes.byref(size)):
                return buf.value
        except Exception:
            return ""
        finally:
            k32.CloseHandle(handle)
        return ""

    try:
        if not k32.Process32FirstW(snapshot, ctypes.byref(entry)):
            return result
        while True:
            try:
                pid = int(entry.th32ProcessID)
                name = entry.szExeFile or ""
                exe = _exe_path(pid)
                meta = _read_pe_metadata(exe)
                is_self = (
                    pid == my_pid
                    or entry.th32ParentProcessID == my_pid
                    or (self_exe and exe.lower() == self_exe)
                )
                result.append(ProcessInfo(
                    pid=pid,
                    name=name,
                    product_name=meta["product_name"],
                    version=meta["version"],
                    exe_path=exe,
                    create_time=_create_time(pid),
                    is_self_bundle=bool(is_self),
                    extra={"parent_pid": int(entry.th32ParentProcessID),
                           "company_name": meta["company_name"]},
                ))
            except Exception:
                continue
            if not k32.Process32NextW(snapshot, ctypes.byref(entry)):
                break
    finally:
        k32.CloseHandle(snapshot)
    return result


def list_candidate_processes() -> list[ProcessInfo]:
    """读取全进程 PE 元数据；读取失败不抛异常，返回已获取到的部分。"""
    try:
        return _enumerate_processes()
    except Exception:
        return []


# ---------------------------------------------------------------------------
# 身份核验
# ---------------------------------------------------------------------------

def verify_product(proc: ProcessInfo) -> bool:
    """
    综合核验进程是否为本产品实例。

    放行条件（满足其一，且不在拒绝清单内）：
    - PE ProductName 为产品专属名，且版本可解析；或命中历史发行包路径/指纹；
    - 产品元数据缺失时，必须命中历史清单路径/指纹，否则视为无法核验。
    """
    if proc is None:
        return False
    if proc.is_self_bundle:
        return False
    if (proc.name or "").lower() in _INTERPRETER_NAMES:
        return False

    product = (proc.product_name or "").strip()
    if (product in PRODUCT_NAMES and _version_tuple(proc.version)
            and proc.extra.get("company_name", "").startswith(AUTHOR)):
        return True
    if product and product not in PRODUCT_NAMES:
        return False
    if _match_manifest(proc) is not None:
        return True
    # V4.6.10（项 9）：产品专属文件名兜底——PE 元数据缺失/被剥离的旧版（V1.0 起）
    # 也能识别。V4.7.1（V47-03）收紧：短名 "JDrop" 不再裸子串匹配，
    # 只认长名子串或发行包命名形态，避免误杀路径含 JDrop 的第三方进程。
    name = (proc.name or "")
    exe = (proc.exe_path or "")
    base = os.path.basename(exe.replace("\\", "/")) or name
    for token in _LONG_PRODUCT_TOKENS:
        if token in name or token in exe:
            return True
    if _RELEASE_NAME_RE.match(base):
        return True
    # V4.8.3：安装版 JDrop.exe（限定安装目录路径，防第三方同名误杀）
    if _INSTALLED_NAME_RE.match(base) and INSTALL_DIR_TOKEN in exe.lower().replace("\\", "/"):
        return True
    return False


def find_old_instances() -> list[ProcessInfo]:
    """核验通过且版本 < 4.7.2.0 的本产品旧实例（不含自身启动器）。"""
    old: list[ProcessInfo] = []
    for proc in list_candidate_processes():
        if proc.is_self_bundle:
            continue
        if not verify_product(proc):
            continue
        if not proc.version:
            entry = _match_manifest(proc)
            if entry:
                proc.version = str(entry.get("version", ""))
        if _version_lt(proc.version, CURRENT_VERSION):
            old.append(proc)
    return old


def same_version_running() -> bool:
    """是否已有同版本（4.7.2.0）实例在运行。"""
    for proc in list_candidate_processes():
        if proc.is_self_bundle:
            continue
        if verify_product(proc) and _version_eq(proc.version, CURRENT_VERSION):
            return True
    return False


# ---------------------------------------------------------------------------
# 互斥锁
# ---------------------------------------------------------------------------

def acquire_mutex() -> Optional[object]:
    """
    获取跨版本命名互斥锁。

    :return: 锁句柄；``None`` 表示已有实例持有，调用方应改走唤起流程。
    """
    if sys.platform != "win32":
        # V4.9.6：非 Windows 改文件锁（旧实现是普通 open("w")，无互斥语义，
        # 两个实例都能打开成功），锁文件放用户数据目录（.app 内 src 目录可能不可写）
        try:
            import user_data
            lock_dir = user_data.data_dir()
        except Exception:
            lock_dir = Path(__file__).resolve().parent.parent
        lock_path = lock_dir / ".lan_drop.lock"
        try:
            lock_dir.mkdir(parents=True, exist_ok=True)
        except OSError:
            pass
        try:
            fcntl = None
            try:
                import fcntl as _fcntl
                fcntl = _fcntl
            except ImportError:
                pass
            fh = open(lock_path, "a+")
        except OSError:
            fh = None
        if fh is None:
            # 无法创建锁文件：允许启动（返回无操作占位），不误判"已有实例"
            class _NoLock:
                def close(self):
                    pass
            return _NoLock()
        if fcntl is not None:
            try:
                fcntl.flock(fh.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
            except OSError:
                fh.close()
                return None  # 已有实例持有锁
        else:
            # 无 fcntl 的平台：O_EXCL 独占创建（进程退出时释放）
            fh.close()

            def _try_excl():
                fd = os.open(str(lock_path), os.O_CREAT | os.O_EXCL | os.O_WRONLY)
                os.write(fd, str(os.getpid()).encode())
                os.close(fd)
            for _attempt in range(2):
                try:
                    _try_excl()
                    class _ExclLock:
                        path = lock_path

                        def close(self):
                            try:
                                self.path.unlink()
                            except OSError:
                                pass
                    return _ExclLock()
                except OSError:
                    # 锁文件已存在：持有者若已死亡则清除重试一次（防崩溃残留死锁）
                    try:
                        old = lock_path.read_text().strip()
                        pid = int(old) if old.isdigit() else 0
                        alive = False
                        if pid > 0:
                            if pid == os.getpid():
                                alive = True   # 本进程已持锁（同进程内再次获取）
                            else:
                                try:
                                    os.kill(pid, 0)
                                    alive = True
                                except PermissionError:
                                    alive = True
                                except OSError:
                                    alive = False
                        if alive:
                            return None  # 已有实例
                        lock_path.unlink(missing_ok=True)
                    except OSError:
                        return None
            return None
        try:
            fh.seek(0)
            fh.truncate()
            fh.write(str(os.getpid()))
            fh.flush()
        except OSError:
            pass
        return fh

    k32 = ctypes.windll.kernel32
    ERROR_ALREADY_EXISTS = 183
    k32.CreateMutexW.restype = ctypes.c_void_p
    handle = k32.CreateMutexW(None, False, APP_MUTEX_NAME)
    if not handle:
        return None
    if k32.GetLastError() == ERROR_ALREADY_EXISTS:
        k32.CloseHandle(handle)
        return None
    return handle


def release_mutex(handle: object) -> None:
    """释放互斥锁；句柄为空直接返回。"""
    if handle is None:
        return
    try:
        if sys.platform == "win32":
            ctypes.windll.kernel32.CloseHandle(handle)
        else:
            handle.close()
    except Exception:
        pass


# ---------------------------------------------------------------------------
# 唤起 / 退出 / 终止 / 端口释放
# ---------------------------------------------------------------------------

def wake_running_instance() -> bool:
    """
    唤起同版已有窗口。本模块仅判断是否存在同版实例并返回结果；
    实际窗口置顶/激活由集成代理处理（本模块不依赖 Tk）。
    """
    return same_version_running()


# ---- 以下内部钩子用于测试替换，真实实现只操作已核验进程 ----

def _open_process(pid: int):
    k32 = ctypes.windll.kernel32
    PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
    SYNCHRONIZE = 0x00100000
    return k32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION | SYNCHRONIZE, False, pid)


def _wait_for_exit(handle, timeout: float) -> bool:
    k32 = ctypes.windll.kernel32
    k32.WaitForSingleObject.argtypes = (wintypes.HANDLE, wintypes.DWORD)
    WAIT_OBJECT_0 = 0x00000000
    deadline = time.monotonic() + max(0.0, timeout)
    while time.monotonic() < deadline:
        remaining = max(1, int((deadline - time.monotonic()) * 1000))
        if k32.WaitForSingleObject(handle, min(remaining, 1000)) == WAIT_OBJECT_0:
            return True
    return False


# V4.9.6：应用内更新/升级链路可注入 IPC 退出钩子（优先于窗口消息）。
# 由宿主（qt_app / launcher）在导入后设置；为 None 时退回窗口消息方案。
IPC_QUIT_HOOK = None

_WM_QUIT_MSG = None


def _force_quit_msg() -> int:
    """注册自定义"强制退出"窗口消息。托盘模式下 WM_CLOSE 会被 closeEvent 吞掉
    （e.ignore()+hide），旧实现 request_exit 5 秒必然超时后被强杀。"""
    global _WM_QUIT_MSG
    if _WM_QUIT_MSG is None:
        try:
            _WM_QUIT_MSG = int(ctypes.windll.user32.RegisterWindowMessageW("JDropForceQuit"))
        except Exception:
            _WM_QUIT_MSG = 0x0010  # 退回 WM_CLOSE
    return _WM_QUIT_MSG


def _request_graceful_exit(pid: int) -> None:
    """向该旧实例的应用窗口发送退出请求：自定义消息（Qt 原生过滤器识别）+ WM_CLOSE 兜底。"""
    user = ctypes.windll.user32
    callback_type = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    user.GetWindowThreadProcessId.argtypes = (wintypes.HWND, ctypes.POINTER(wintypes.DWORD))
    user.GetWindowTextW.argtypes = (wintypes.HWND, wintypes.LPWSTR, ctypes.c_int)
    user.PostMessageW.argtypes = (wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM)
    quit_msg = _force_quit_msg()

    @callback_type
    def notify(hwnd, _):
        owner = wintypes.DWORD()
        user.GetWindowThreadProcessId(hwnd, ctypes.byref(owner))
        if owner.value == pid:
            title = ctypes.create_unicode_buffer(256)
            user.GetWindowTextW(hwnd, title, len(title))
            if any(title.value.startswith(name) for name in PRODUCT_NAMES):
                user.PostMessageW(hwnd, quit_msg, 0, 0)
                user.PostMessageW(hwnd, 0x0010, 0, 0)  # WM_CLOSE 兜底（旧版无过滤器）
        return True

    user.EnumWindows(notify, 0)


def request_exit(pid: int, timeout: float = 5.0) -> bool:
    """
    请求正常退出并等待退出。返回是否在超时内退出。

    V4.9.6：优先走 IPC quit 钩子（真实退出，托盘 hide 不再挡路），
    失败退回窗口消息。仅打开查询/同步权限，不执行强制终止。
    """
    handle = _open_process(pid)
    if not handle:
        return False
    try:
        hook = IPC_QUIT_HOOK
        if hook is not None:
            try:
                hook()
            except Exception:
                pass
            if _wait_for_exit(handle, min(timeout, 3.0)):
                return True
        _request_graceful_exit(pid)
        return _wait_for_exit(handle, timeout)
    finally:
        try:
            ctypes.windll.kernel32.CloseHandle(handle)
        except Exception:
            pass


def terminate_verified(pid: int, create_time: float) -> bool:
    """核对旧版本及进程创建时间，在同一个句柄上终止并等待退出。"""
    if create_time <= 0:
        return False
    target = next((proc for proc in list_candidate_processes() if proc.pid == pid), None)
    if not target or not verify_product(target) or target.create_time != create_time:
        return False
    entry = _match_manifest(target) if not target.version else None
    version = target.version or (str(entry.get("version", "")) if entry else "")
    if not _version_lt(version, CURRENT_VERSION):
        return False
    kernel = ctypes.windll.kernel32
    kernel.TerminateProcess.argtypes = (wintypes.HANDLE, wintypes.UINT)
    handle = kernel.OpenProcess(0x1000 | 0x100000 | 1, False, pid)
    if not handle:
        return False
    try:
        values = [wintypes.FILETIME() for _ in range(4)]
        if not kernel.GetProcessTimes(handle, *(ctypes.byref(value) for value in values)):
            return False
        ticks = (values[0].dwHighDateTime << 32) | values[0].dwLowDateTime
        if (ticks - 116444736000000000) / 10_000_000 != create_time:
            return False
        return bool(kernel.TerminateProcess(handle, 0)) and _wait_for_exit(handle, 3)
    finally:
        kernel.CloseHandle(handle)


def close_old_instances(instances: list[ProcessInfo]) -> None:
    """用户确认后并行终止快照中已核验的旧版，不等待窗口退出。"""
    from concurrent.futures import ThreadPoolExecutor

    if not instances:
        return
    with ThreadPoolExecutor(max_workers=min(len(instances), 8)) as workers:
        futures = [workers.submit(terminate_verified, proc.pid, proc.create_time)
                   for proc in instances]
        for future in futures:
            future.result()


def wait_ports_released(ports: list[int], timeout: float) -> bool:
    """等待本机监听端口全部释放；超时返回 False。"""
    if not ports:
        return True
    deadline = time.monotonic() + max(0.0, timeout)

    def _still_listening(port: int) -> bool:
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
            sock.settimeout(0.25)
            try:
                sock.connect(("127.0.0.1", port))
                return True
            except OSError:
                return False

    while time.monotonic() < deadline:
        if not any(_still_listening(int(p)) for p in ports):
            return True
        time.sleep(0.2)
    return not any(_still_listening(int(p)) for p in ports)
