# -*- mode: python ; coding: utf-8 -*-
# JDrop V4.8.2 Windows x64 onefile 打包配置
#
# V4.8.2 体积优化（相对 V4.8.1 的 28.3 MB 保持）：
#   1. Analysis 层 DLL/数据过滤器 _qt_bin_filter —— PyInstaller 的 excludes 对 Qt DLL 依赖链无效
#      （Qt6Gui 隐式拖入 Qt6Network / opengl32sw 等），必须在 TOC 层按文件名剔除；
#   2. 仅保留 qtbase_zh_CN.qm（输入框右键菜单中文化所需），其余 98 个语言包剔除；
#   3. PIL 仅用 ImageDraw + resize + ImageFilter（Logo 阴影），剔除全部未用编解码器；
#   4. 标准库重型模块（test / unittest / sqlite3 / distutils 等）剔除。
# 入口 / 架构 / 协议与 V4.8.0 完全一致，不新增业务功能。
import os

ROOT = os.path.dirname(SPECPATH)
RES = os.path.join(ROOT, "resources")

datas = [
    (os.path.join(RES, "app_icon.ico"), "."),
    (os.path.join(RES, "app_icon.png"), "."),
    (os.path.join(RES, "tray_normal.png"), "."),
    (os.path.join(RES, "tray_ask.png"), "."),
    (os.path.join(RES, "tray_transfer.png"), "."),
    (os.path.join(RES, "tray_unread.png"), "."),
]
for sub in ("avatars", "avatar_previews"):
    src = os.path.join(RES, sub)
    if os.path.isdir(src):
        datas.append((src, os.path.join("resources", sub)))


def _qt_bin_filter(toc):
    """剔除未使用的 Qt DLL / 平台插件 / 图像编解码器 / 非中文翻译。"""
    DROP_DLL = (
        # 未使用的 Qt 模块（代码仅 import QtCore / QtGui / QtSvg / QtWidgets）
        "Qt6Quick", "Qt6Qml", "Qt6QmlModels", "Qt6QmlMeta", "Qt6QmlWorkerScript",
        "Qt6Pdf", "Qt6Network", "Qt6OpenGL", "Qt6VirtualKeyboard", "Qt6OpenGLWidgets",
        "QtNetwork", "QtQml", "QtQuick", "QtPdf", "QtOpenGL",
        # 软件 OpenGL 回退（19.7 MB）；本程序只用 qwindows + Direct2D
        "opengl32sw",
        # Qt 图像格式插件（头像 / 图标均为 PNG，由 Qt 内置 png 处理器解码）
        "qtiff", "qjpeg", "qwebp", "qgif", "qicns", "qtga", "qwbmp", "qpdf",
        # 不用的平台插件 / 网络后端
        "qtvirtualkeyboardplugin", "qtuiotouchplugin", "qminimal", "qoffscreen",
        "qopensslbackend", "qcertonlybackend", "qnetworklistmanager",
    )
    out = []
    for dest, src, kind in toc:
        base = os.path.basename(str(dest))
        if base.endswith(".qm") and not base.startswith("qtbase_zh_CN"):
            continue
        if any(base.startswith(d) for d in DROP_DLL):
            continue
        out.append((dest, src, kind))
    return out


a = Analysis(
    [os.path.join(ROOT, "src", "qt_app.py")],
    pathex=[os.path.join(ROOT, "src")],
    binaries=[],
    datas=datas,
    hiddenimports=[
        "lan_core", "qt_backend", "qt_theme", "qt_icons", "qt_widgets", "qt_models",
        "qt_chat_model", "qt_pages_message", "qt_pages_transfer", "qt_pages_settings",
        "qt_dialogs", "emoji_data", "avatar_library", "app_icon", "system_notify",
        "file_categories", "time_service", "single_instance", "system_info",
        "network_tools", "firewall_tools", "user_data",
        "PySide6.QtCore", "PySide6.QtGui", "PySide6.QtWidgets", "PySide6.QtSvg",
    ],
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=[
        # Tk 全家桶（V4.8.0 架构规范：彻底移除）
        "tkinter", "_tkinter", "tkinterdnd2", "pystray", "PIL._tkinter_finder",
        # 旧版 UI 模块（已被 qt_* 替代）
        "ui_icons", "ui_components", "flat_widgets", "ui_theme", "lan_drop",
        "qt_ui", "qt_no_tk",
        # 未使用的 Qt Python 绑定
        "PySide6.QtQml", "PySide6.QtQuick", "PySide6.QtNetwork", "PySide6.QtOpenGL",
        "PySide6.QtPdf", "PySide6.QtPdfWidgets", "PySide6.QtVirtualKeyboard", "PySide6.QtQmlModels",
        "PySide6.QtMultimedia", "PySide6.QtWebEngineCore", "PySide6.QtWebEngineWidgets", "PySide6.QtSql",
        "PySide6.QtTest", "PySide6.QtXml", "PySide6.QtPrintSupport", "PySide6.QtOpenGLWidgets",
        "PySide6.QtHelp", "PySide6.QtSpatialAudio", "PySide6.QtUiTools", "PySide6.QtDesigner",
        "PySide6.QtAsyncio", "PySide6.QtCharts", "PySide6.QtDataVisualization", "PySide6.Qt3DCore",
        # PIL 未用编解码器与子模块（保留 Image / ImageDraw / ImageFilter / FontFile）
        "PIL.AviImagePlugin", "PIL.AvifImagePlugin", "PIL.WebPImagePlugin", "PIL.TiffImagePlugin",
        "PIL.Jpeg2KImagePlugin", "PIL.IcoImagePlugin", "PIL.MicImagePlugin", "PIL.PcxImagePlugin",
        "PIL.PsdImagePlugin", "PIL.IptcImagePlugin", "PIL.ImtImagePlugin", "PIL.EpsImagePlugin",
        "PIL.FitsImagePlugin", "PIL.FliImagePlugin", "PIL.FpxImagePlugin", "PIL.GbrImagePlugin",
        "PIL.GifImagePlugin", "PIL.BufrStubImagePlugin", "PIL.FitsStubImagePlugin", "PIL.GribStubImagePlugin",
        "PIL.Hdf5StubImagePlugin", "PIL.McIdasImagePlugin", "PIL.MpoImagePlugin",
        "PIL.PalmImagePlugin", "PIL.PixarImagePlugin", "PIL.PpmImagePlugin",
        "PIL.SgiImagePlugin", "PIL.XbmImagePlugin", "PIL.XpmImagePlugin", "PIL.CurImagePlugin",
        "PIL.DcxImagePlugin", "PIL.FtexImagePlugin", "PIL.ImImagePlugin", "PIL.WmfImagePlugin",
        "PIL.BlpImagePlugin", "PIL.DdsImagePlugin",
        "PIL.ImageCms", "PIL.ImageTk", "PIL.ImageQt", "PIL.ImageShow",
        "PIL.ImageOps", "PIL.ImageChops", "PIL.ImageEnhance", "PIL.ImageStat", "PIL.ImagePalette",
        # 标准库未用重型模块
        "test", "unittest", "pydoc", "doctest", "xmlrpc", "lib2to3",
        "distutils", "setuptools", "pkg_resources", "sqlite3", "_sqlite3", "dbm", "curses",
    ],
    noarchive=False,
    optimize=0,
)
a.binaries = _qt_bin_filter(a.binaries)
a.datas = _qt_bin_filter(a.datas)
pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    a.binaries,
    a.datas,
    [],
    name="JDrop（原局域网传输助手）_V4.8.2",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=True,
    upx_exclude=[],
    runtime_tmpdir=None,
    console=False,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch="x64",
    codesign_identity=None,
    entitlements_file=None,
    version=os.path.join(ROOT, "file_version_info.py"),
    icon=[os.path.join(RES, "app_icon.ico")],
)
