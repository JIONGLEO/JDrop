"""JDrop V4.9.9.1 macOS .app 组装（可在任意平台执行）。

V4.8.4 起改为「原生运行时 + 脚本启动器」方案：
- Python 3.13 原生运行时来自 python-build-standalone（install_only，可重定位）；
- PySide6-Essentials / shiboken6 / pillow / segno 使用官方 universal2 / mac 轮子；
- 启动器为 POSIX shell 脚本（CFBundleExecutable），无需跨平台编译 C；
- 产物为 .app 的 ZIP，macOS 14+，arm64 与 x86_64 分别组装。
署名：小囧同学
"""
import ast
import hashlib
import io
import os
import plistlib
import stat
import sys
import tarfile
import zipfile
from pathlib import Path, PurePosixPath

from PIL import Image

BASE = Path(__file__).resolve().parents[1]
DEPS = BASE / "build/mac/deps"
VERSION = "4.9.9.1"
TITLE = "JDrop · 局域网传输助手"
SHORT_TITLE = "JDrop"
EXEC_NAME = "JDrop"
NAME = f"JDrop_V{VERSION}"

LAUNCHER = """#!/bin/bash
# JDrop 启动器：定位 Resources 内原生运行时并拉起主程序
HERE="$(cd "$(dirname "$0")" && pwd)"
RES="$HERE/../Resources"
export PYTHONHOME="$RES/runtime"
export PYTHONPATH="$RES/runtime/lib/python3.13/site-packages:$RES/src"
export QT_MAC_WANTS_LAYER=1
cd "$RES/src" || exit 1
exec "$RES/runtime/bin/python3.13" -m qt_app
"""


def package(arch):
    root = f"{NAME}.app/Contents/"
    tar_arch = "aarch64" if arch == "arm64" else arch
    runtime = DEPS / f"python-{tar_arch}.tar.gz"
    assert runtime.is_file(), runtime
    target = BASE / "dist" / f"{NAME}_macOS_{arch}.zip"
    target.parent.mkdir(parents=True, exist_ok=True)
    temp = target.with_suffix(".partial")
    seen = set()
    with zipfile.ZipFile(temp, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=6) as output:
        def put(name, data, mode=stat.S_IFREG | 0o644):
            assert not PurePosixPath(name).is_absolute() and ".." not in PurePosixPath(name).parts
            if name in seen:
                raise ValueError(f"duplicate output {name}")
            seen.add(name)
            entry = zipfile.ZipInfo(root + name, (2026, 12, 1, 0, 0, 0))
            entry.create_system = 3
            entry.external_attr = mode << 16
            output.writestr(entry, data, compress_type=zipfile.ZIP_DEFLATED, compresslevel=6)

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
        for file in sorted((BASE / "src").glob("*.py")):
            content = file.read_bytes()
            ast.parse(content)
            put("Resources/src/" + file.name, content)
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
                    # V4.9.9 瘦身：Qt 模块白名单（应用仅用 Widgets/Gui/Core/Svg，
                    # 保留 Network 作为潜在间接依赖）+ 插件/翻译/绑定最小集；
                    # 剔除 Quick/Qml/Pdf/Multimedia 等未用大模块与 .pyi/示例/测试
                    if name.startswith("PySide6/Qt6/lib/"):
                        keep = ("libQt6Core.", "libQt6Gui.", "libQt6Widgets.",
                                "libQt6Svg.", "libQt6Network.", "libQt6DBus.",
                                "libQt6Bundled", "libQt6UiTools" )
                        if not name.split("/")[-1].startswith(keep):
                            continue
                    if name.startswith("PySide6/Qt6/plugins/"):
                        plat_keep = ("platforms/libqcocoa", "platforms/libqminimal",
                                     "styles/libqmacstyle", "imageformats/libqjpeg",
                                     "imageformats/libqgif", "imageformats/libqico",
                                     "imageformats/libqsvg", "iconengines/libqsvgicon")
                        if not any(name.endswith(k.split("/", 1)[1]) and
                                   name.startswith("PySide6/Qt6/plugins/" + k.split("/", 1)[0])
                                   for k in plat_keep):
                            continue
                    if name.startswith("PySide6/Qt6/translations/") and \
                            "qtbase_zh_CN" not in name:
                        continue
                    if name.startswith("PySide6/") and name.endswith(".pyi"):
                        continue
                    bind = name.split("/")[-1]
                    if name.startswith("PySide6/") and name.endswith(".so") and \
                            "shiboken6" not in name and \
                            bind.split(".")[0] not in ("QtCore", "QtGui", "QtWidgets",
                                                       "QtSvg", "QtNetwork"):
                        continue
                    if "/test/" in name or "/tests/" in name or \
                            name.endswith(".dist-info/RECORD"):
                        continue
                    put("Resources/runtime/lib/python3.13/site-packages/" + name, archive.read(item),
                        0o100755 if name.endswith((".so", ".dylib")) else 0o100644)
    with zipfile.ZipFile(temp) as check:
        assert check.testzip() is None
    os.replace(temp, target)
    print(target, target.stat().st_size, hashlib.sha256(target.read_bytes()).hexdigest())


if __name__ == "__main__":
    package(sys.argv[1] if len(sys.argv) > 1 else "arm64")
