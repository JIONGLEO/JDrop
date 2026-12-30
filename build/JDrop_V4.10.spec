# -*- mode: python ; coding: utf-8 -*-
# JDrop · 局域网传输助手 V4.9 Windows x64 onefile 主程序打包配置
# 命名：V4.9 起输出固定名 JDrop.exe（安装目录内），由安装器内嵌分发。
# 体积策略沿用 V4.8.1/4.8.2：TOC 层剔除未用 Qt DLL / 翻译 / PIL 编解码器。
# 新增模块：mobile_web（手机 PWA）/ update_checker（GitHub 更新）/
#           qt_mobile_dialog / qt_update_dialog / segno（纯 Python 二维码）。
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
    # V4.9.9：官方品牌资产整目录打包（单文件条目同 dest 会相互覆盖——
    # 曾导致 _MEI 里 JDrop_Logo_V2.png 的内容实为 ICO）
    (os.path.join(RES, "brand"), os.path.join("resources", "brand")),
    # V5.3 / M-01：手机端四 Tab 页面（打包后在 _MEIPASS 根，build_mobile_html 读取）
    (os.path.join(ROOT, "src", "mobile_v3.html"), "."),
]
for sub in ("avatars", "avatar_previews", "avatars_v2"):
    src = os.path.join(RES, sub)
    if os.path.isdir(src):
        datas.append((src, os.path.join("resources", sub)))


def _qt_bin_filter(toc):
    DROP_DLL = (
        "Qt6Quick", "Qt6Qml", "Qt6QmlModels", "Qt6QmlMeta", "Qt6QmlWorkerScript",
        "Qt6Pdf", "Qt6Network", "Qt6OpenGL", "Qt6VirtualKeyboard", "Qt6OpenGLWidgets",
        "QtNetwork", "QtQml", "QtQuick", "QtPdf", "QtOpenGL",
        "opengl32sw",
        "qtiff", "qjpeg", "qwebp", "qgif", "qicns", "qtga", "qwbmp", "qpdf",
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
        "lan_core", "core", "net", "core.changelog", "qt_scaffold",
        "qt_backend", "qt_theme", "qt_icons", "qt_widgets", "qt_models",
        "qt_pages_transfer", "qt_pages_settings",
        "qt_dialogs", "emoji_data", "avatar_library", "app_icon", "system_notify",
        "file_categories", "time_service", "single_instance", "system_info",
        "network_tools", "firewall_tools", "user_data",
        "mobile_web", "update_checker", "qt_mobile_dialog", "qt_update_dialog", "segno",
        "device_registry", "transfer_router", "gateway_link", "qt_pages_home",
        "PySide6.QtCore", "PySide6.QtGui", "PySide6.QtWidgets", "PySide6.QtSvg",
        "brand_png_b64",   # V4.9.9：官方 PNG 内嵌兜底（logo.py 三级降级第 2 级）
        "autostart",       # V4.11.1：开机自启动（函数内延迟导入，显式收录确保打包）
        # V5.3 新增模块：统一控制面 / 桌面外壳 / 页面增强
        "core.state_machine", "net.cancel_registry", "control_ui",
        "qt_theme_v3", "qt_shell_v530", "qt_pages_v530", "system_integration",
    ],
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=[
        "tkinter", "_tkinter", "tkinterdnd2", "pystray", "PIL._tkinter_finder",
        "ui_icons", "ui_components", "flat_widgets", "ui_theme", "lan_drop",
        "qt_ui", "qt_no_tk", "launcher", "installer",
        "PySide6.QtQml", "PySide6.QtQuick", "PySide6.QtNetwork", "PySide6.QtOpenGL",
        "PySide6.QtPdf", "PySide6.QtPdfWidgets", "PySide6.QtVirtualKeyboard", "PySide6.QtQmlModels",
        "PySide6.QtMultimedia", "PySide6.QtWebEngineCore", "PySide6.QtWebEngineWidgets", "PySide6.QtSql",
        "PySide6.QtTest", "PySide6.QtXml", "PySide6.QtPrintSupport", "PySide6.QtOpenGLWidgets",
        "PySide6.QtHelp", "PySide6.QtSpatialAudio", "PySide6.QtUiTools", "PySide6.QtDesigner",
        "PySide6.QtAsyncio", "PySide6.QtCharts", "PySide6.QtDataVisualization", "PySide6.Qt3DCore",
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
    name="JDrop",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    # V4.13.2: UPX off - compressed Qt DLLs are a classic SmartScreen/AV
    # false-positive trigger and add decompression to every cold start.
    upx=False,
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


