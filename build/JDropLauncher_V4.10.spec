# -*- mode: python ; coding: utf-8 -*-
# JDropLauncher V4.9：启动器/更新器，纯标准库，目标体积 ~7MB
import os
ROOT = os.path.dirname(SPECPATH)
RES = os.path.join(ROOT, "resources")

a = Analysis(
    [os.path.join(ROOT, "src", "launcher.py")],
    pathex=[os.path.join(ROOT, "src")],
    binaries=[], datas=[], hiddenimports=[],
    excludes=["tkinter", "_tkinter", "PySide6", "PIL", "lan_core", "mobile_web",
              "update_checker", "test", "unittest", "pydoc", "doctest", "xmlrpc",
              "sqlite3", "_sqlite3", "dbm", "curses", "setuptools", "pkg_resources"],
    noarchive=False, optimize=0,
)
pyz = PYZ(a.pure)
exe = EXE(
    pyz, a.scripts, a.binaries, a.datas, [],
    name="JDropLauncher",
    debug=False, strip=False, upx=False, runtime_tmpdir=None,
    console=False, target_arch="x64",
    version=os.path.join(ROOT, "build", "version_launcher.py"),
    icon=[os.path.join(RES, "app_icon.ico")],
)


