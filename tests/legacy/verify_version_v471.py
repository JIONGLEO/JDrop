# -*- coding: utf-8 -*-
"""V4.7.2（V47-01）PE 版本字段一致性验收。

四个版本字段 + OriginalFilename 必须全部一致，且 FixedFileInfo(Raw) 与
StringFileInfo 不得再出现 V4.7 的 4.6.8.0 / 4.7.0.0 错配。
"""
import sys, pathlib, subprocess, hashlib

EXE = pathlib.Path(r"E:\JDrop_V4.7.2\dist\JDrop（原局域网传输助手）_V4.7.2.exe")
WANT_VER = "4.7.2.0"
FAIL = []


def check(name, cond, detail=""):
    print(("OK   " if cond else "FAIL ") + name + (f"   {detail}" if detail else ""))
    if not cond:
        FAIL.append(name)


ps = (
    f'$v=(Get-Item -LiteralPath "{EXE}").VersionInfo;'
    '"FileVersion=" + $v.FileVersion;'
    '"ProductVersion=" + $v.ProductVersion;'
    '"FileVersionRaw=" + $v.FileVersionRaw;'
    '"ProductVersionRaw=" + $v.ProductVersionRaw;'
    '"OriginalFilename=" + $v.OriginalFilename;'
    '"ProductName=" + $v.ProductName;'
    '"CompanyName=" + $v.CompanyName;'
    '"LegalCopyright=" + $v.LegalCopyright'
)
out = subprocess.run(["pwsh", "-NoProfile", "-Command", ps],
                     capture_output=True, text=True, encoding="utf-8")
fields = {}
for line in out.stdout.splitlines():
    if "=" in line:
        k, _, v = line.partition("=")
        fields[k.strip()] = v.strip()
print("实测 PE 字段：")
for k, v in fields.items():
    print(f"  {k:20} {v}")

check("StringFileInfo FileVersion", fields.get("FileVersion") == WANT_VER, fields.get("FileVersion"))
check("StringFileInfo ProductVersion", fields.get("ProductVersion") == WANT_VER, fields.get("ProductVersion"))
check("FixedFileInfo filevers(Raw)", fields.get("FileVersionRaw") == WANT_VER, fields.get("FileVersionRaw"))
check("FixedFileInfo prodvers(Raw)", fields.get("ProductVersionRaw") == WANT_VER, fields.get("ProductVersionRaw"))
check("OriginalFilename 与实际文件名一致",
      fields.get("OriginalFilename") == EXE.name,
      f"{fields.get('OriginalFilename')} vs {EXE.name}")
check("ProductName", fields.get("ProductName") == "JDrop", fields.get("ProductName"))
check("CompanyName 署名", fields.get("CompanyName") == "小囧同学", fields.get("CompanyName"))
check("版权三处之一（PE）", fields.get("LegalCopyright") == "Copyright © 2026 小囧同学",
      fields.get("LegalCopyright"))
check("不再残留 4.6.8.0", "4.6.8.0" not in out.stdout)

# 源码侧版本常量一致性
sys.path.insert(0, str(EXE.parents[1] / "src"))
import lan_drop as app, single_instance as si
check("APP_VERSION", app.APP_VERSION == "V4.7.2", app.APP_VERSION)
check("CHANGELOG 首条", app.CHANGELOG[0][0] == "V4.7.2", app.CHANGELOG[0][0])
check("single_instance.CURRENT_VERSION", si.CURRENT_VERSION == WANT_VER, si.CURRENT_VERSION)
check("V4.7 指纹已入清单",
      any(e.get("sha256") == "6354c5069b1c75a7e05ffff5e58a55db5b167943a0dd5e68225445ab6883deb9"
          for e in si._BUILTIN_MANIFEST))

sha = hashlib.sha256(EXE.read_bytes()).hexdigest()
print(f"\nEXE  {EXE.name}")
print(f"size {EXE.stat().st_size}")
print(f"sha256 {sha}")
print(f"\n失败项 {len(FAIL)} {FAIL}")
sys.exit(1 if FAIL else 0)
