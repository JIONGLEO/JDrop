# -*- coding: utf-8 -*-
"""校验 macOS .app zip 结构（不运行，仅静态检查）。"""
import plistlib
import stat
import zipfile
from pathlib import Path

BASE = Path(__file__).resolve().parents[1]
SRC = {p.name for p in (BASE / "src").glob("*.py")}
MACHO64 = {b"\xcf\xfa\xed\xfe", b"\xfe\xed\xfa\xcf"}  # LE/BE MH_MAGIC_64
FAT = {b"\xca\xfe\xba\xbe", b"\xbe\xba\xfe\xca"}

for arch in ("arm64", "x86_64"):
    z = BASE / "dist" / f"JDrop_V4.9.9.1_macOS_{arch}.zip"
    with zipfile.ZipFile(z) as zf:
        assert zf.testzip() is None, "zip corrupt"
        names = zf.namelist()
        root = "JDrop_V4.9.9.1.app/Contents/"
        info = plistlib.loads(zf.read(root + "Info.plist"))
        assert info["CFBundleShortVersionString"] == "4.9.9.1", info
        assert info["LSMinimumSystemVersion"] == "14.0"
        li = zf.getinfo(root + "MacOS/JDrop")
        assert (li.external_attr >> 16) & 0o777 == 0o755, oct(li.external_attr >> 16)
        launcher = zf.read(root + "MacOS/JDrop").decode()
        assert "-m qt_app" in launcher
        py = zf.read(root + "Resources/runtime/bin/python3.13")[:8]
        assert py[:4] in MACHO64, py
        cpu = int.from_bytes(py[4:8], "little")
        want_cpu = 0x0100000C if arch == "arm64" else 0x01000007
        assert cpu == want_cpu, f"runtime cpu {cpu:#x}"
        # 架构一致性：pillow .so 的 cputype
        pil = [n for n in names if "PIL/_imaging" in n and n.endswith(".so")]
        assert pil, "pillow missing"
        ph = zf.read(pil[0])[:8]
        assert ph[:4] in MACHO64 and int.from_bytes(ph[4:8], "little") == want_cpu, ph.hex()
        # universal2 Qt 核心与 cocoa 插件
        qtcore = [n for n in names if n.endswith("QtCore.abi3.so")]
        assert qtcore, "QtCore missing"
        assert zf.read(qtcore[0])[:4] in FAT, "Qt not universal2"
        cocoa = [n for n in names if "plugins/platforms/libqcocoa" in n]
        assert cocoa, "cocoa plugin missing"
        # 源码齐全（含 4.9.5 新模块）
        packed = {n.rsplit("/", 1)[1] for n in names if n.startswith(root + "Resources/src/")}
        missing = SRC - packed
        assert not missing, missing
        for key in ("gateway_link.py", "transfer_router.py", "mobile_web.py",
                    "device_registry.py", "qt_pages_home.py", "lan_core.py"):
            assert key in packed
        # 资源
        assert any("resources/app_icon.png" in n for n in names)
        assert any("resources/avatars/" in n for n in names)
        assert any(n.endswith("JDrop.icns") for n in names)
        # 架构专属轮子不串包
        if arch == "arm64":
            assert not any("x86_64" in n and "pillow" in n.lower() for n in names)
        print(f"PASS {arch}: {len(names)} entries, runtime cpu {cpu:#x}, "
              f"pillow {ph[:4].hex()}, Qt universal2 OK, src {len(packed)} files")
print("MAC_PKG_VERIFY_OK")