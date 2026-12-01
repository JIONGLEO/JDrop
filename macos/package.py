"""Assemble a Finder .app ZIP using native, unmodified macOS runtime binaries."""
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
VERSION = "4.7.3"
TITLE = "JDrop（原局域网传输助手）"
SHORT_TITLE = "JDrop"
# V4.7.1（V47-11）：可执行文件更名为 JDrop，活动监视器不再显示旧名 LANDrop。
# 启动器 main.c 用 _NSGetExecutablePath 自定位，不依赖文件名；
# 运行时 PYTHONHOME/TCL/TK 路径均与可执行名无关，改名不影响启动。
EXEC_NAME = "JDrop"
NAME = f"{TITLE}_V{VERSION}"
HASHES = {
    "arm64":"7a4782de058c014842060d6aafe7cf9532c30943a5fe1eb24b8ec682d542e5d4",
    "x86_64":"fc8c4f2b52eee203f670fb9fb4139319ce789370406f4f90915475cf68d9ee15",
}


def package(arch):
    root = f"{NAME}.app/Contents/"
    tar_arch = "aarch64" if arch == "arm64" else arch
    runtime = DEPS / f"python-{tar_arch}.tar.gz"
    assert hashlib.sha256(runtime.read_bytes()).hexdigest() == HASHES[arch]
    target = BASE / "dist" / f"{NAME}_macOS_{arch}.zip"
    temp = target.with_suffix(".partial")
    seen = set()
    with zipfile.ZipFile(temp, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=6) as output:
        def put(name, data, mode=stat.S_IFREG | 0o644):
            assert not PurePosixPath(name).is_absolute() and ".." not in PurePosixPath(name).parts
            if name in seen:
                raise ValueError(f"duplicate output {name}")
            seen.add(name)
            entry = zipfile.ZipInfo(root+name, (2026,11,30,0,0,0))
            entry.create_system = 3
            entry.external_attr = mode << 16
            output.writestr(entry, data, compress_type=zipfile.ZIP_DEFLATED, compresslevel=6)

        plist = dict(CFBundleIdentifier="com.xiaojiong.landrop", CFBundleName=SHORT_TITLE, CFBundleDisplayName=TITLE,
                     CFBundleVersion=VERSION, CFBundleShortVersionString=VERSION, CFBundleExecutable=EXEC_NAME,
                     CFBundleIconFile="LANDrop.icns", CFBundleDevelopmentRegion="zh_CN",
                     CFBundlePackageType="APPL", CFBundleInfoDictionaryVersion="6.0",
                     LSApplicationCategoryType="public.app-category.utilities", LSMinimumSystemVersion="13.0" if arch == "arm64" else "12.0",
                     NSHighResolutionCapable=True, NSLocalNetworkUsageDescription="发现局域网同事并直接传输文件和消息。",
                     NSHumanReadableCopyright="Copyright © 2026 小囧同学")
        put("Info.plist", plistlib.dumps(plist))
        put("MacOS/"+EXEC_NAME, (BASE/f"build/mac/LANDrop-{arch}").read_bytes(), 0o100755)
        icon = io.BytesIO()
        with Image.open(BASE/"resources/app_icon.png") as im:
            im.convert("RGBA").save(icon, format="ICNS")
        put("Resources/LANDrop.icns", icon.getvalue())
        for file in sorted((BASE/"src").glob("*.py")):
            content = file.read_bytes()
            ast.parse(content)
            put("Resources/src/"+file.name, content)
        for file in sorted((BASE/"resources").rglob("*")):
            if file.is_file() and file.suffix.lower() in {".png", ".svg"}:
                put("Resources/"+file.relative_to(BASE).as_posix(), file.read_bytes())
        with tarfile.open(runtime, "r:gz") as archive:
            for member in archive:
                name = member.name.removeprefix("python/")
                if (member.isdir() or name.startswith(("include/", "share/man/", "lib/pkgconfig/", "lib/python3.13/config-"))
                    or (name.startswith("bin/") and name not in ("bin/python3.13", "bin/python3", "bin/python"))
                    or "/site-packages/pip" in name or name.endswith((".pyc",".a"))):
                    continue
                if member.issym():
                    put("Resources/runtime/"+name, member.linkname.encode(), stat.S_IFLNK | 0o777)
                elif member.isfile():
                    put("Resources/runtime/"+name, archive.extractfile(member).read(), stat.S_IFREG | (member.mode & 0o755))
        wheels = list((DEPS/arch).glob("*.whl"))
        assert len(wheels) == 6
        for wheel in wheels:
            with zipfile.ZipFile(wheel) as archive:
                for item in archive.infolist():
                    name = item.filename
                    if item.is_dir():
                        continue
                    if name.startswith("tkinterdnd2/tkdnd/") and not name.startswith(
                            "tkinterdnd2/tkdnd/" + ("osx-arm64/" if arch == "arm64" else "osx-x64/")):
                        continue
                    if ".data/" in name:
                        category, _, rel = name.split(".data/", 1)[1].partition("/")
                        if category not in ("platlib","purelib"):
                            continue
                        name = rel
                    put("Resources/runtime/lib/python3.13/site-packages/"+name, archive.read(item),
                        0o100755 if name.endswith((".so",".dylib")) else 0o100644)
    with zipfile.ZipFile(temp) as check:
        assert check.testzip() is None
    os.replace(temp, target)
    print(target, target.stat().st_size, hashlib.sha256(target.read_bytes()).hexdigest())


if __name__ == "__main__":
    package(sys.argv[1])
