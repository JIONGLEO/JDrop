# -*- mode: python ; coding: utf-8 -*-
# JDrop_V4.8.3_Setup：安装器，内嵌主程序与启动器（先构建二者再构建本包）
import os
ROOT = os.path.dirname(SPECPATH)
RES = os.path.join(ROOT, "resources")
DIST = os.path.join(ROOT, "dist")

datas = [
    (os.path.join(DIST, "JDrop.exe"), "."),
    (os.path.join(DIST, "JDropLauncher.exe"), "."),
]

a = Analysis(
    [os.path.join(ROOT, "src", "installer.py")],
    pathex=[os.path.join(ROOT, "src")],
    binaries=[], datas=datas, hiddenimports=[],
    excludes=["tkinter", "_tkinter", "PySide6", "PIL", "lan_core", "mobile_web",
              "update_checker", "launcher", "test", "unittest", "pydoc", "doctest",
              "xmlrpc", "sqlite3", "_sqlite3", "dbm", "curses", "setuptools", "pkg_resources"],
    noarchive=False, optimize=0,
)
pyz = PYZ(a.pure)
exe = EXE(
    pyz, a.scripts, a.binaries, a.datas, [],
    name="JDrop_V4.8.3_Setup",
    debug=False, strip=False, upx=False, runtime_tmpdir=None,
    console=False, target_arch="x64",
    version=os.path.join(ROOT, "build", "version_setup.py"),
    icon=[os.path.join(RES, "app_icon.ico")],
)
