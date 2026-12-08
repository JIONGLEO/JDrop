# -*- coding: utf-8 -*-
"""update_checker —— V4.8.3 GitHub 自动更新。

- 检测：GET api.github.com/repos/JIONGLEO/JDrop/releases/latest（urllib 标准库，
  自动走系统代理，超时 8s，失败静默；未认证限流 60 次/小时，启动检查一次足够）
- 下载：Release 资产 JDrop.exe（便携主程序）→ user_data/updates/，带进度事件
- 校验：Release 资产 SHA256SUMS.txt；不符拒绝应用
- 应用：仅安装版（安装目录含 install.json + JDropLauncher.exe）支持覆盖更新；
  弹窗确认 → 启动 JDropLauncher.exe --apply → 主程序退出 → 覆盖 → 重启
- 隐私：仅访问 GitHub API / 资产下载，不携带任何用户数据；可在设置中关闭
署名：小囧同学
"""
from __future__ import annotations

import hashlib
import json
import os
import platform
import re
import shutil
import subprocess
import sys
import threading
import time
import urllib.request
from pathlib import Path

import lan_core as core

REPO = "JIONGLEO/JDrop"
API_LATEST = f"https://api.github.com/repos/{REPO}/releases/latest"
RELEASES_PAGE = f"https://github.com/{REPO}/releases/latest"
UA = f"JDrop-Updater/{core.APP_VERSION}"
TIMEOUT = 8
DOWNLOAD_TIMEOUT = 30
RATE_LIMIT_BACKOFF = 600   # V4.9.8：触发 GitHub 限流后的退避窗口（秒）


def latest_tag_via_redirect() -> str | None:
    """V4.9.8：版本探测走 releases/latest 重定向页（302 → /tag/vX.Y.Z），
    不消耗 GitHub API 配额——匿名 API 60 次/小时/IP，多设备共用公网出口
    极易触发 403 rate limit。返回形如 "v4.9.8" 的 tag 或 None。"""
    try:
        req = urllib.request.Request(RELEASES_PAGE, headers={"User-Agent": UA})
        with _opener().open(req, timeout=TIMEOUT) as resp:
            url = resp.geturl()
        m = re.search(r"/(?:releases/tag|releases)/[^/]*/?tag/([vV][\w.\-]+)|"
                      r"/releases/tag/([vV][\w.\-]+)", url)
        if not m:
            # geturl 已是最终页（无重定向），直接从 URL 提取
            m2 = re.search(r"/tag/([vV][\w.\-]+)", url)
            return m2.group(1) if m2 else None
        return m.group(1) or m.group(2)
    except Exception:
        return None


def _version_tuple(text: str) -> tuple:
    m = re.search(r"[vV]?(\d+)(?:\.(\d+))?(?:\.(\d+))?(?:\.(\d+))?", str(text or ""))
    if not m:
        return ()
    nums = [int(g or 0) for g in m.groups()]
    # V4.9.5：位数归一化——tag v4.9.4.0 与本地 V4.9.4 视为同版，
    # 旧实现 (4,9,4,0) > (4,9,4) 导致同版无限提示更新
    while nums and nums[-1] == 0:
        nums.pop()
    return tuple(nums)


def is_newer(remote: str, local: str = core.APP_VERSION) -> bool:
    # V4.9.5：预发布标签不作为正式版推送
    if re.search(r"-(?:rc|beta|alpha|dev|preview)", str(remote or ""), re.I):
        return False
    r, l = _version_tuple(remote), _version_tuple(local)
    return bool(r) and bool(l) and r > l


def install_dir() -> Path | None:
    """安装版判定：
    - Windows：exe 同目录有 JDropLauncher.exe（V4.9.5 起）；
    - macOS（V4.9.9）：脚本位于 *.app/Contents/Resources/src 下即视为安装版，
      返回 .app 所在目录（升级 ZIP 下载到用户 updates 目录，不写 /Applications）。"""
    if sys.platform == "darwin":
        try:
            p = Path(__file__).resolve()
            parts = p.parts
            for i, seg in enumerate(parts):
                if seg.endswith(".app"):
                    return p.parents[len(parts) - i - 2]
        except Exception:
            return None
        return None
    if not getattr(sys, "frozen", False):
        return None
    d = Path(sys.executable).parent
    if (d / "JDropLauncher.exe").is_file():
        return d
    return None


def asset_name_for_platform(version: str) -> str:
    """V4.9.9：按平台返回对应安装资产名（mac zip 按 CPU 架构）。
    注意：正式版仅分发 Setup.exe + macOS zip（不含便携 JDrop.exe），
    实际下载请优先用 pick_asset() 按 Release 真实资产名匹配。"""
    if sys.platform == "darwin":
        arch = "arm64" if platform.machine() == "arm64" else "x86_64"
        return f"JDrop_V{version.lstrip('vV')}_macOS_{arch}.zip"
    return "JDrop.exe"


def pick_asset(assets: dict) -> str:
    """V4.11.1：按平台从 Release 真实资产名里挑选下载资产，不依赖 tag 拼名。
    - Windows：优先 *_Setup.exe（安装器，正式版唯一分发物）；无则回退便携 JDrop.exe。
    - macOS：按 CPU 架构匹配 *_macOS_arm64.zip / *_macOS_x86_64.zip；再回退任意 mac zip。
    返回资产名（在 assets 中一定存在），找不到返回 ""。"""
    names = [str(n) for n in assets.keys()]
    if sys.platform == "darwin":
        arch = "arm64" if platform.machine() == "arm64" else "x86_64"
        # V4.12：仅精确匹配本架构 zip，不做跨架构兜底——自 V4.12 起不再分发
        # Intel(x86_64) 包，Intel Mac 检查更新时返回空并提示不再支持，
        # 避免误下 arm64 包导致装上无法运行的版本。
        for n in names:
            if n.lower().endswith(".zip") and f"macos_{arch}" in n.lower():
                return n
        return ""
    # Windows / 其他：优先安装器
    for n in names:
        low = n.lower()
        if low.endswith(".exe") and "setup" in low:
            return n
    if "JDrop.exe" in names:
        return "JDrop.exe"
    return ""


def updates_dir() -> Path:
    d = core.user_data.data_dir() / "updates"
    d.mkdir(parents=True, exist_ok=True)
    return d


def _opener():
    # 自动使用系统代理（含用户本机 127.0.0.1:10809 之类），无代理直连
    return urllib.request.build_opener(urllib.request.ProxyHandler(urllib.request.getproxies()))


def _get_json(url: str) -> dict:
    req = urllib.request.Request(url, headers={
        "User-Agent": UA, "Accept": "application/vnd.github+json"})
    with _opener().open(req, timeout=TIMEOUT) as resp:
        return json.loads(resp.read(2 * 1024 * 1024).decode("utf-8"))


class UpdateChecker:
    """状态机：idle → checking → available → downloading → ready → applying。"""

    def __init__(self, ctx):
        self.ctx = ctx
        self.state = "idle"
        self.latest: dict = {}
        self.error = ""
        self.downloaded_path = ""
        self.progress = 0.0
        self._lock = threading.Lock()
        self._notified_version = ""
        self._rate_limited_until = 0.0   # V4.9.8：403 限流退避

    # ---------------- 检测 ----------------
    def check_async(self, manual: bool = False):
        with self._lock:
            if self.state in ("checking", "downloading"):
                return
            if time.time() < self._rate_limited_until:
                if manual:
                    wait = int(self._rate_limited_until - time.time())
                    self.ctx.event_queue.put({
                        "type": "update_error",
                        "error": f"GitHub 更新源限流中，约 {max(wait // 60 + 1, 1)} 分钟后可重试（不影响使用）"})
                return
            self.state = "checking"
        threading.Thread(target=self._check, args=(manual,), daemon=True).start()

    def _check(self, manual: bool):
        try:
            # V4.9.8：先走重定向页探测版本（无 API 配额）；无新版即收工，
            # 仅判定有新版时才调 API 拿发布说明与资产清单
            tag = latest_tag_via_redirect()
            if tag and not is_newer(tag):
                self.state = "idle"
                self.latest = {"version": tag, "notes": "", "assets": {},
                               "html_url": RELEASES_PAGE, "published": ""}
                if manual:
                    self.ctx.event_queue.put({"type": "update_none",
                                              "version": core.APP_VERSION})
                return
            data = _get_json(API_LATEST)
            tag = str(data.get("tag_name", ""))
            assets = {str(a.get("name", "")): str(a.get("browser_download_url", ""))
                      for a in data.get("assets", []) if isinstance(a, dict)}
            info = {"version": tag, "notes": str(data.get("body", ""))[:8000],
                    "assets": assets, "html_url": str(data.get("html_url", RELEASES_PAGE)),
                    "published": str(data.get("published_at", ""))}
            self.latest = info
            if is_newer(tag):
                self.state = "available"
                ev = {"type": "update_available", "version": tag,
                      "notes": info["notes"], "manual": manual,
                      "installed": install_dir() is not None}
                self.ctx.event_queue.put(ev)
            else:
                self.state = "idle"
                if manual:
                    self.ctx.event_queue.put({"type": "update_none",
                                              "version": core.APP_VERSION})
        except Exception as e:
            self.state = "idle"
            self.error = str(e)
            s = str(e)
            if "403" in s or "rate limit" in s.lower():
                # V4.9.8：限流退避——匿名配额按 IP 计，多设备共享出口时易触发
                self._rate_limited_until = time.time() + RATE_LIMIT_BACKOFF
                if manual:
                    self.ctx.event_queue.put({"type": "update_error",
                                              "error": "GitHub 更新源限流（多设备共享同一 "
                                                       f"出口 IP 的匿名配额），约 {RATE_LIMIT_BACKOFF // 60} 分钟后"
                                                       "自动恢复；不影响任何传输功能，也可直接从 "
                                                       "Release 页手动下载"})
                    return
            if manual:
                self.ctx.event_queue.put({"type": "update_error", "error": str(e)})

    # ---------------- 下载 ----------------
    def download_async(self):
        with self._lock:
            if self.state != "available" or self.downloading():
                return
            self.state = "downloading"
            self.progress = 0.0
        threading.Thread(target=self._download, daemon=True).start()

    def downloading(self) -> bool:
        return self.state == "downloading"

    def _download(self):
        info = self.latest
        ver = info.get("version", "new")
        assets = info.get("assets", {})
        # V4.11.1：按平台从真实资产名挑选（Windows 用 Setup.exe，mac 用架构 zip），
        # 不再依赖 tag 拼名，也不会因正式版没有便携 exe 而失败。
        asset = pick_asset(assets)
        url = assets.get(asset, "")
        sums_url = assets.get("SHA256SUMS.txt", "")
        if not url:
            self.state = "available"
            if sys.platform == "darwin" and platform.machine() != "arm64":
                msg = "自 V4.12 起不再提供 Intel(x86_64) 版本，请改用 Apple Silicon 版"
            elif sys.platform == "darwin":
                msg = "该版本未提供可用的 macOS 安装包资产"
            else:
                msg = "该版本未提供可用的安装器资产"
            self.ctx.event_queue.put({"type": "update_error", "error": msg})
            return
        dest = updates_dir() / asset
        part = dest.with_suffix(dest.suffix + ".part")
        try:
            req = urllib.request.Request(url, headers={"User-Agent": UA})
            with _opener().open(req, timeout=DOWNLOAD_TIMEOUT) as resp:
                total = int(resp.headers.get("Content-Length", 0) or 0)
                done = 0
                last = 0.0
                h = hashlib.sha256()
                with open(part, "wb") as out:
                    while True:
                        chunk = resp.read(256 * 1024)
                        if not chunk:
                            break
                        out.write(chunk)
                        h.update(chunk)
                        done += len(chunk)
                        now = time.time()
                        if total and now - last > 0.25:
                            last = now
                            self.progress = done / total
                            self.ctx.event_queue.put({"type": "update_progress",
                                                      "progress": self.progress})
            actual = h.hexdigest()
            # SHA256 校验（Release 必须附带 SHA256SUMS.txt）
            expected = ""
            if sums_url:
                req2 = urllib.request.Request(sums_url, headers={"User-Agent": UA})
                with _opener().open(req2, timeout=TIMEOUT) as resp2:
                    text = resp2.read(64 * 1024).decode("utf-8", "ignore")
                for line in text.splitlines():
                    parts = line.split()
                    if len(parts) >= 2 and parts[1].lstrip("*") == asset:
                        expected = parts[0].strip().lower()
                        break
            if not expected:
                raise ValueError("Release 缺少 SHA256SUMS.txt，无法校验，已拒绝")
            if actual != expected:
                raise ValueError("SHA256 校验不符，安装包可能被篡改，已拒绝")
            os.replace(part, dest)
            self.downloaded_path = str(dest)
            self.state = "ready"
            self.ctx.event_queue.put({"type": "update_ready", "version": ver,
                                      "path": str(dest), "sha256": actual,
                                      "installed": install_dir() is not None})
        except Exception as e:
            try:
                part.unlink()
            except OSError:
                pass
            self.state = "available"
            self.error = str(e)
            self.ctx.event_queue.put({"type": "update_error", "error": str(e)})

    # ---------------- 应用（覆盖更新 + 重启） ----------------
    def apply_and_restart(self) -> tuple:
        """返回 (ok, msg)。ok=True 时调用方应立即退出主程序。

        V4.9.9：macOS 不做自动覆盖（独立版本并存，禁止直接替换 /Applications）——
        下载并校验完成后在 Finder 中显示 ZIP，提示手动解压替换。"""
        d = install_dir()
        if d is None:
            return False, "当前为便携/源码运行，请到 Release 页下载安装版"
        if self.state != "ready" or not Path(self.downloaded_path).is_file():
            return False, "更新包尚未下载完成"
        if sys.platform == "darwin":
            return self._mac_apply_and_restart()
        # V4.11.1：正式版分发的是 Setup.exe——静默运行安装器即完成覆盖升级
        # （安装器 PrepareToInstall 会结束旧进程、装完自动启动新版），
        # 不再走"替换便携 JDrop.exe"的 launcher --apply 路径。
        if Path(self.downloaded_path).name.lower().endswith(".exe") and \
                "setup" in Path(self.downloaded_path).name.lower():
            try:
                subprocess.Popen(
                    [self.downloaded_path, "/VERYSILENT", "/SUPPRESSMSGBOXES", "/NORESTART"],
                    close_fds=True,
                    creationflags=getattr(subprocess, "DETACHED_PROCESS", 0)
                    | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0))
                return True, "正在安装更新，程序即将重启"
            except Exception as e:
                return False, f"启动安装器失败：{e}"
        launcher = d / "JDropLauncher.exe"
        target = d / "JDrop.exe"
        # 写 pending.json：更新器据此复核 SHA256；若更新中途失败，
        # 下次经快捷方式启动时启动器会自动补完更新
        # V4.9.5：原子写（断电截断不再产生坏清单）+ 流式摘要（不整包入内存）
        try:
            ok = core.save_json_atomic(d / "pending.json", {
                "src": self.downloaded_path, "dst": str(target),
                "sha256": core.sha256_file(Path(self.downloaded_path)),
                "version": self.latest.get("version", ""), "ts": time.time(),
            })
            if not ok:
                return False, "写入更新清单失败"
        except Exception as e:
            return False, f"写入更新清单失败：{e}"
        try:
            subprocess.Popen(
                [str(launcher), "--apply", self.downloaded_path, str(target), "--restart"],
                cwd=str(d), close_fds=True,
                creationflags=getattr(subprocess, "DETACHED_PROCESS", 0)
                | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0))
        except Exception as e:
            return False, f"启动更新器失败：{e}"
        return True, "正在更新，程序即将重启"

    def _mac_apply_and_restart(self) -> tuple:
        """V4.10-beta4：macOS 覆盖安装——解压新版 .app 并就地替换
        /Applications 中的旧版，然后从新版重启。任一步失败回退为
        Finder 显示 ZIP 手动替换。需真机验证。"""
        zip_path = Path(self.downloaded_path)
        # 定位当前运行的 .app 包路径
        app_path = None
        try:
            parts = Path(__file__).resolve().parts
            for i, seg in enumerate(parts):
                if seg.endswith(".app"):
                    app_path = Path(*parts[:i + 1])
                    break
        except Exception:
            app_path = None
        try:
            import tempfile
            import zipfile as _zf
            tmp = Path(tempfile.mkdtemp(prefix="jdrop_upd_"))
            with _zf.ZipFile(zip_path) as z:
                z.extractall(tmp)
            new_app = next(tmp.glob("*.app"), None)
            if new_app is None:
                raise FileNotFoundError("更新包内未找到 .app")
            # 保留旧版可执行权限位（shell 启动器）
            exe = new_app / "Contents" / "MacOS"
            if exe.is_dir():
                for f in exe.iterdir():
                    try:
                        f.chmod(0o755)
                    except OSError:
                        pass
            if app_path is not None and app_path.is_dir() and os.access(str(app_path.parent), os.W_OK):
                old = app_path.with_suffix(".app.old")
                try:
                    if old.exists():
                        shutil.rmtree(old, ignore_errors=True)
                    os.rename(app_path, old)
                    shutil.copytree(new_app, app_path, symlinks=True)
                    shutil.rmtree(old, ignore_errors=True)
                    final = app_path
                except OSError:
                    # 回滚：旧版若已改名则恢复
                    if old.exists() and not app_path.exists():
                        os.rename(old, app_path)
                    raise
            else:
                # 无权限就地替换（如从 DMG/下载运行）：放到 /Applications
                dest = Path("/Applications") / new_app.name
                if os.access("/Applications", os.W_OK):
                    final = dest
                    if dest.exists():
                        shutil.rmtree(dest, ignore_errors=True)
                    shutil.copytree(new_app, dest, symlinks=True)
                else:
                    raise PermissionError("/Applications 不可写")
            shutil.rmtree(tmp, ignore_errors=True)
            subprocess.Popen(["open", str(final)])
            return True, "更新完成，正在重启新版 JDrop。"
        except Exception as e:
            try:
                subprocess.Popen(["open", "-R", str(zip_path)])
            except Exception:
                pass
            return True, (f"自动覆盖未成功（{type(e).__name__}），已在访达中定位更新包。"
                          "请解压后将新 JDrop.app 拖入「应用程序」替换旧版。")

    def open_release_page(self):
        url = self.latest.get("html_url") or RELEASES_PAGE
        try:
            os.startfile(url)  # Windows
        except Exception:
            pass
