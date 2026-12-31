"""JDrop V4.10.2 macOS .app 组装（可在任意平台执行）。

V4.8.4 起改为「原生运行时 + 脚本启动器」方案：
- Python 3.13 原生运行时来自 python-build-standalone（install_only，可重定位）；
- PySide6-Essentials / shiboken6 / pillow / segno 使用官方 universal2 / mac 轮子；
- 启动器为 POSIX shell 脚本（CFBundleExecutable），无需跨平台编译 C；
- 产物为 .app 的 ZIP，macOS 14+，arm64 与 x86_64 分别组装。
V4.10-beta4：① 容量瘦身——打包仅含 Qt 运行时可达模块，剔除 Tk 旧栈
（lan_drop/flat_widgets/ui_components/ui_icons/ui_theme/mac_platform）与
死代码（qt_pages_message/qt_chat_model）及 Windows 专用 installer/launcher；
② 覆盖安装——首次运行自动把 .app 移入 /Applications 并替换旧版、就地重启。
署名：小囧同学
"""
import ast
import hashlib
import io
import os
import plistlib
import stat
import struct
import sys
import tarfile
import zipfile
from pathlib import Path, PurePosixPath

from PIL import Image

BASE = Path(__file__).resolve().parents[1]
DEPS = BASE / "build/mac/deps"
VERSION = "5.3.1.0"
TITLE = "JDrop · 局域网传输助手"
SHORT_TITLE = "JDrop"
EXEC_NAME = "JDrop"
NAME = f"JDrop_V{VERSION}"

# Mach-O CPU 类型
_CPU_ARM64 = 0x0100000C


def _thin_macho_arm64(data: bytes) -> bytes:
    """V4.12：把 universal2 的 Mach-O fat 二进制瘦身为仅 arm64 切片（纯 Python，
    无需 macOS lipo）。非 fat 或无 arm64 切片则原样返回。可显著减小 .so/.dylib 体积。"""
    if len(data) < 8:
        return data
    magic = struct.unpack_from(">I", data, 0)[0]
    if magic not in (0xCAFEBABE, 0xCAFEBABF):
        return data                      # 已是 thin 或非 Mach-O
    nfat = struct.unpack_from(">I", data, 4)[0]
    is64 = (magic == 0xCAFEBABF)
    off = 8
    for _ in range(nfat):
        if is64:
            cputype, cpusub, a_off, a_size, _align = struct.unpack_from(">IIQQQ", data, off)
            off += 32
        else:
            cputype, cpusub, a_off, a_size, _align = struct.unpack_from(">IIIII", data, off)
            off += 20
        if cputype == _CPU_ARM64 and 0 < a_off <= len(data) and a_off + a_size <= len(data):
            return data[a_off:a_off + a_size]
    return data


def _macho_qt_refs(data: bytes) -> set:
    """解析 Mach-O（先 thin 成 arm64）的 LC_LOAD_DYLIB/WEAK/REEXPORT，
    返回其引用的 Qt 框架名集合（如 QtGui→QtDBus）。"""
    data = _thin_macho_arm64(data)
    if len(data) < 32 or struct.unpack_from("<I", data, 0)[0] != 0xFEEDFACF:
        return set()
    ncmds = struct.unpack_from("<I", data, 16)[0]
    off = 32
    out = set()
    DY = {0xC, 0x8000000C, 0x1F}
    for _ in range(ncmds):
        if off + 8 > len(data):
            break
        cmd, cmdsize = struct.unpack_from("<II", data, off)
        if cmdsize == 0:
            break
        if cmd in DY:
            try:
                no = struct.unpack_from("<I", data, off + 8)[0]
                e = data.index(b"\x00", off + no)
                s = data[off + no:e].decode("utf-8", "ignore")
                base = s.split("/")[-1].split(".framework")[0]
                if base.startswith("Qt") and len(base) > 2:
                    out.add(base)
            except (ValueError, struct.error):
                pass
        off += cmdsize
    return out


# 应用直接 import 的 Qt 模块（源码扫描确认）；依赖闭包会自动补齐其链接的框架。
_SEED_FRAMEWORKS = {"QtCore", "QtGui", "QtWidgets", "QtSvg"}
_SEED_PLUGINS = ("platforms/libqcocoa.dylib", "platforms/libqminimal.dylib",
                 "styles/libqmacstyle.dylib", "iconengines/libqsvgicon.dylib",
                 "imageformats/libqjpeg.dylib", "imageformats/libqgif.dylib",
                 "imageformats/libqico.dylib", "imageformats/libqsvg.dylib")


def _compute_keep_frameworks(wheel_paths) -> set:
    """V4.13：从种子框架 + 保留插件出发，沿 Mach-O 依赖做闭包，返回需保留的
    Qt 框架名集合。自动补齐 QtGui→QtDBus 这类隐式依赖，避免因手删必需框架
    导致 .app 无法启动（V4.12 正是删了 QtDBus 使 mac 打不开）。"""
    fw_bin = {}
    plugin_bins = []
    open_zfs = []
    try:
        for wp in wheel_paths:
            try:
                zf = zipfile.ZipFile(wp)
            except (OSError, zipfile.BadZipFile):
                continue
            open_zfs.append(zf)
            for n in zf.namelist():
                if "/Qt/lib/" in n and ".framework/Versions/A/" in n:
                    seg = n.split("/Qt/lib/")[1].split("/")[0]
                    if seg.endswith(".framework"):
                        fwname = seg[:-len(".framework")]
                        if n.rsplit("/", 1)[-1] == fwname:
                            fw_bin[fwname] = (zf, n)
                elif n.startswith("PySide6/Qt/plugins/"):
                    rel = n[len("PySide6/Qt/plugins/"):]
                    if rel in _SEED_PLUGINS:
                        plugin_bins.append((zf, n))
        keep = set()
        stack = [f for f in _SEED_FRAMEWORKS if f in fw_bin]
        for zf, n in plugin_bins:
            for r in _macho_qt_refs(zf.read(n)):
                if r in fw_bin:
                    stack.append(r)
        while stack:
            f = stack.pop()
            if f in keep or f not in fw_bin:
                continue
            keep.add(f)
            zf, path = fw_bin[f]
            for r in _macho_qt_refs(zf.read(path)):
                if r in fw_bin and r not in keep:
                    stack.append(r)
    finally:
        for zf in open_zfs:
            try:
                zf.close()
            except OSError:
                pass
    return keep


# V4.10-beta4 瘦身：Qt 运行时（qt_app 可达闭包）不需要的模块，打包时排除。
# 源码仍保留（旧测试依赖），仅不进 .app，零运行时风险。
EXCLUDE_SRC = {
    "lan_drop", "flat_widgets", "ui_components", "ui_icons", "ui_theme",
    "mac_platform", "qt_pages_message", "qt_chat_model", "installer", "launcher",
}

# V4.12 体积深度压缩：应用 Qt 运行时仅需以下模块（源码只 import QtCore/QtGui/QtWidgets/QtSvg），
# 其余框架/plugins/工具/qml/QtNetwork 全剔除。
KEEP_FRAMEWORKS = {"QtCore", "QtGui", "QtWidgets", "QtSvg"}
KEEP_ABI3 = {"QtCore", "QtGui", "QtWidgets", "QtSvg"}
KEEP_PLUGINS = {
    "platforms/libqcocoa.dylib", "platforms/libqminimal.dylib",
    "styles/libqmacstyle.dylib",
    "imageformats/libqjpeg.dylib", "imageformats/libqgif.dylib",
    "imageformats/libqico.dylib", "imageformats/libqsvg.dylib",
    "iconengines/libqsvgicon.dylib",
}
DROP_TOOLS = {"qmlls", "qmlformat", "qmllint", "lupdate", "lrelease", "uic", "moc",
              "rcc", "qmake", "macdeployqt", "androiddeployqt", "qmltyperegistrar"}


def _is_macho_binary(name: str) -> bool:
    """判断是否为需要瘦身的 Mach-O：.so/.dylib，或 framework 主二进制
    （…/QtGui.framework/Versions/A/QtGui，无扩展名、非 Resources/Helpers）。"""
    if name.endswith((".so", ".dylib")):
        return True
    if ".framework/Versions/A/" in name and "/Resources/" not in name and "/Helpers/" not in name:
        base = name.rsplit("/", 1)[-1]
        if "." not in base:
            return True
    return False


LAUNCHER = """#!/bin/bash
# JDrop 启动器：定位 Resources 内原生运行时并拉起主程序
HERE="$(cd "$(dirname "$0")" && pwd)"
RES="$HERE/../Resources"

# V4.10-beta4：安装自动进入「应用程序」——若本 .app 不在 /Applications 且可写，
# 自动复制到 /Applications（覆盖同名旧版）并从那里重启，用户无需手动拖拽。
APP_PATH="$(cd "$HERE/../.." && pwd)"
APP_NAME="$(basename "$APP_PATH")"
case "$APP_PATH" in
  /Applications/*) : ;;                       # 已在应用程序目录，正常启动
  *)
    DEST="/Applications/$APP_NAME"
    if [ -w /Applications ] && [ -d "$APP_PATH" ]; then
      if [ -d "$DEST" ]; then rm -rf "$DEST.tmp" 2>/dev/null; fi
      if cp -R "$APP_PATH" "$DEST.tmp" 2>/dev/null; then
        if [ -d "$DEST" ]; then mv "$DEST" "$DEST.old" 2>/dev/null; fi
        mv "$DEST.tmp" "$DEST" 2>/dev/null && rm -rf "$DEST.old" 2>/dev/null
        # 就地从新版重启（open 会用 LaunchServices 解析到 /Applications 副本）
        open "$DEST" 2>/dev/null && exit 0
      else
        rm -rf "$DEST.tmp" 2>/dev/null
      fi
    fi
    ;;
esac

export PYTHONHOME="$RES/runtime"
export PYTHONPATH="$RES/runtime/lib/python3.13/site-packages:$RES/src"
export QT_MAC_WANTS_LAYER=1
cd "$RES/src" || exit 1
exec "$RES/runtime/bin/python3.13" -m qt_app
"""



def verify_package(zip_path):
    """发版门禁：确认包内子包结构完整，并真的能 import 传输内核。

    core/ 与 net/ 是 Qt-free 的（tests/qt_arch_check.py 强制），因此可以在任意
    平台用当前解释器直接验证，不必等到 Mac 上才发现打包漏文件。
    """
    import subprocess
    import tempfile

    with zipfile.ZipFile(zip_path) as z:
        names = [n.replace("\\", "/") for n in z.namelist()]
        src_files = [n for n in names if "/Contents/Resources/src/" in n and n.endswith(".py")]
        have_core = [n for n in src_files if "/Resources/src/core/" in n]
        have_net = [n for n in src_files if "/Resources/src/net/" in n]
        must = ["Contents/Resources/src/lan_core.py",
                "Contents/Resources/src/core/__init__.py",
                "Contents/Resources/src/net/__init__.py",
                "Contents/Resources/src/mobile_v3.html"]
        roots = {n.split("/Contents/")[0] for n in names if "/Contents/" in n}
        rel = set()
        for n in names:
            for r in roots:
                if n.startswith(r + "/Contents/"):
                    rel.add(n[len(r) + 1:])
        for m in must:
            assert m in rel, ("包内缺少关键文件: " + m)
        assert len(have_core) >= 8 and len(have_net) >= 2, (
            f"子包不完整 core={len(have_core)} net={len(have_net)}（疑似仍在漏打包）")
        tmp = tempfile.mkdtemp(prefix="jdrop_pkg_verify_")
        for n in src_files:
            d = os.path.join(tmp, n.split("/Resources/", 1)[1].replace("/", os.sep))
            os.makedirs(os.path.dirname(d), exist_ok=True)
            with open(d, "wb") as fh:
                fh.write(z.read(n))
    code = ("import sys; sys.path.insert(0, r'%s');"
            "import lan_core; print('KERNEL_IMPORT_OK', lan_core.APP_VERSION)"
            % os.path.join(tmp, "src"))
    r = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True)
    assert r.returncode == 0, "包内内核无法导入：" + (r.stderr or r.stdout)[-400:]
    print("VERIFY_OK", (r.stdout or "").strip(), "core=%d net=%d" % (len(have_core), len(have_net)))


def package(arch):
    root = f"{NAME}.app/Contents/"
    tar_arch = "aarch64" if arch == "arm64" else arch
    runtime = DEPS / f"python-{tar_arch}.tar.gz"
    assert runtime.is_file(), runtime
    target = BASE / "dist" / f"{NAME}_macOS_{arch}.zip"
    target.parent.mkdir(parents=True, exist_ok=True)
    temp = target.with_suffix(".partial")
    seen = set()
    with zipfile.ZipFile(temp, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=9) as output:
        def put(name, data, mode=stat.S_IFREG | 0o644):
            assert not PurePosixPath(name).is_absolute() and ".." not in PurePosixPath(name).parts
            if name in seen:
                raise ValueError(f"duplicate output {name}")
            seen.add(name)
            entry = zipfile.ZipInfo(root + name, (2026, 12, 1, 0, 0, 0))
            entry.create_system = 3
            entry.external_attr = mode << 16
            output.writestr(entry, data, compress_type=zipfile.ZIP_DEFLATED, compresslevel=9)

        plist = dict(
            CFBundleIdentifier="com.xiaojiong.jdrop", CFBundleName=SHORT_TITLE,
            CFBundleDisplayName=SHORT_TITLE, CFBundleVersion=VERSION,
            CFBundleShortVersionString=VERSION, CFBundleExecutable=EXEC_NAME,
            CFBundleIconFile="JDrop.icns", CFBundleDevelopmentRegion="zh_CN",
            CFBundlePackageType="APPL", CFBundleInfoDictionaryVersion="6.0",
            LSApplicationCategoryType="public.app-category.utilities",
            LSMinimumSystemVersion="14.0", NSHighResolutionCapable=True,
            NSLocalNetworkUsageDescription="发现局域网同事并直接传输文件和消息；手机扫码互传需要本地网络访问。",
            NSHumanReadableCopyright="Copyright © 2026 小囧同学")
        put("Info.plist", plistlib.dumps(plist))
        put("MacOS/" + EXEC_NAME, LAUNCHER.encode(), 0o100755)
        icon = io.BytesIO()
        with Image.open(BASE / "resources/app_icon.png") as im:
            im.convert("RGBA").save(icon, format="ICNS")
        put("Resources/JDrop.icns", icon.getvalue())
        # V4.15.1 修复（P0）：**递归**打包 src，保留 core/ 与 net/ 子包目录结构。
        # 旧实现用 glob("*.py") 只收顶层文件；自 V4.13.4 源码拆出 src/core、src/net
        # 之后，macOS 包内缺这两个子包，启动即在 lan_core.py 触发
        # ModuleNotFoundError: No module named 'core'（已用 V4.15.0 发布产物复现）。
        for file in sorted((BASE / "src").rglob("*.py")):
            rel = file.relative_to(BASE / "src")
            if "__pycache__" in rel.parts:
                continue
            # 顶层脚本仍按名单排除（Tk 遗留 / 构建期模块）；子包内部模块一律保留
            if len(rel.parts) == 1 and file.stem in EXCLUDE_SRC:
                continue
            content = file.read_bytes()
            ast.parse(content)          # 语法门禁（保留原有行为）
            put("Resources/src/" + "/".join(rel.parts), content)
        # V5.3 / M-01：手机端 v3 页面为运行时资源，必须随包分发
        mobile_v3 = BASE / "src" / "mobile_v3.html"
        assert mobile_v3.is_file(), mobile_v3
        put("Resources/src/mobile_v3.html", mobile_v3.read_bytes())
        # V4.9.9：品牌资产单一来源——app_icon.png（Web/托盘用）+ brand/master.svg
        # + brand/menubar_template.png；排除可再生成的 app_icon_*.png / .ico / .icns 副本
        for file in sorted((BASE / "resources").rglob("*")):
            if not file.is_file() or file.suffix.lower() not in {".png", ".svg"}:
                continue
            rel = file.relative_to(BASE).as_posix()
            name_l = file.name.lower()
            if name_l.startswith("app_icon_") or name_l == "app_icon.ico":
                continue
            put("Resources/" + rel, file.read_bytes())
        with tarfile.open(runtime, "r:gz") as archive:
            for member in archive:
                name = member.name.removeprefix("python/")
                if (member.isdir() or name.startswith(("include/", "share/man/", "lib/pkgconfig/", "lib/python3.13/config-"))
                    or (name.startswith("bin/") and name not in ("bin/python3.13", "bin/python3", "bin/python"))
                    or "/site-packages/pip" in name or name.endswith((".pyc", ".a"))
                    # V4.9.9：运行时瘦身——无用标准库（不涉及 ssl/网络/哈希）
                    or name.startswith(("lib/python3.13/idlelib/", "lib/python3.13/test/",
                                        "lib/python3.13/turtledemo/", "lib/python3.13/ensurepip/"))):
                    continue
                if member.issym():
                    put("Resources/runtime/" + name, member.linkname.encode(), stat.S_IFLNK | 0o777)
                elif member.isfile():
                    put("Resources/runtime/" + name, archive.extractfile(member).read(), stat.S_IFREG | (member.mode & 0o755))
        wheels = sorted((DEPS / "wheels").glob("*.whl"))
        assert len(wheels) >= 4, wheels
        # V4.13：按 Mach-O 依赖闭包自动算出需保留的 Qt 框架（补齐 QtGui→QtDBus 等隐式依赖）
        keep_fw = _compute_keep_frameworks(wheels)
        for wheel in wheels:
            # 按架构筛选：universal2 / any 通用；arm64 与 x86_64 专用轮子只进对应包
            wn = wheel.name.lower()
            if "universal2" not in wn and "-any.whl" not in wn:
                if arch == "arm64" and "arm64" not in wn:
                    continue
                if arch == "x86_64" and "x86_64" not in wn:
                    continue
            with zipfile.ZipFile(wheel) as archive:
                for item in archive.infolist():
                    name = item.filename
                    if item.is_dir():
                        continue
                    if ".data/" in name:
                        category, _, rel = name.split(".data/", 1)[1].partition("/")
                        if category not in ("platlib", "purelib"):
                            continue
                        name = rel
                    # V4.12 体积深度压缩：修正过滤器路径（真实轮子是 PySide6/Qt/…，
                    # 旧代码误写 PySide6/Qt6/… 导致框架/plugins/翻译从未被排除）。
                    # 应用仅用 QtCore/QtGui/QtWidgets/QtSvg/QtNetwork，其余全剔。
                    if name.startswith("PySide6/Qt/lib/"):
                        fw = name[len("PySide6/Qt/lib/"):].split("/")[0]
                        fwname = fw[:-len(".framework")] if fw.endswith(".framework") else fw
                        if fwname not in keep_fw and not fw.startswith("libpyside"):
                            continue
                    elif name.startswith("PySide6/Qt/qml/"):
                        continue
                    elif name.startswith("PySide6/Qt/plugins/"):
                        rel = name[len("PySide6/Qt/plugins/"):]
                        if rel not in KEEP_PLUGINS:
                            continue
                    elif name.startswith("PySide6/Qt/translations/"):
                        if "qtbase_zh_CN" not in name:
                            continue
                    elif name.startswith(("PySide6/Qt/metatypes/", "PySide6/Qt/include/",
                                          "PySide6/Qt/libexec/", "PySide6/Qt/bin/",
                                          "PySide6/Qt/mkspecs/", "PySide6/Qt/modules/",
                                          "PySide6/include/")):
                        continue
                    elif name.startswith("PySide6/") and name.endswith(".abi3.so"):
                        bind = name[len("PySide6/"):].split(".")[0]
                        if bind not in KEEP_ABI3:
                            continue
                    elif name.startswith("PySide6/") and ".app/" in name:
                        continue
                    elif name.startswith("PySide6/") and name.split("/")[-1] in DROP_TOOLS:
                        continue
                    if name.startswith("PySide6/") and name.endswith(".pyi"):
                        continue
                    if "/test/" in name or "/tests/" in name or \
                            name.endswith(".dist-info/RECORD"):
                        continue
                    payload = archive.read(item)
                    # V4.13.1：不再对二进制做 Mach-O 瘦身。瘦身会改写二进制字节，
                    # 破坏 PySide6/shiboken 自带的代码签名，导致 macOS 判定"已损坏/
                    # 危害安全"且无法通过右键打开放行。保留原始（universal2）二进制，
                    # 签名完整；体积仍靠"依赖闭包 + 模块剔除"从 134MB 降到约 55MB。
                    put("Resources/runtime/lib/python3.13/site-packages/" + name, payload,
                        0o100755 if name.endswith((".so", ".dylib")) else 0o100644)
    with zipfile.ZipFile(temp) as check:
        assert check.testzip() is None
    verify_package(temp)
    os.replace(temp, target)
    print(target, target.stat().st_size, hashlib.sha256(target.read_bytes()).hexdigest())


if __name__ == "__main__":
    package(sys.argv[1] if len(sys.argv) > 1 else "arm64")
