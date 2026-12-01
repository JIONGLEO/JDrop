# -*- mode: python ; coding: utf-8 -*-
# JDrop（原局域网传输助手）V4.8.2 Windows 版本资源（PyInstaller --version-file）
# V4.8.2：FixedFileInfo 与 StringFileInfo 必须同步为 4.8.2.0；
# OriginalFilename 必须与实际输出 exe 文件名完全一致。署名 Copyright © 2026 小囧同学。
# 注意：PyInstaller 用 eval() 解析本文件，只能是单个 VSVersionInfo 表达式，
# 不得引入变量赋值语句（否则打包报 Failed to deserialize VSVersionInfo）。

VSVersionInfo(
    ffi=FixedFileInfo(
        filevers=(4, 8, 2, 0),
        prodvers=(4, 8, 2, 0),
        mask=0x3F,
        flags=0x0,
        OS=0x40004,          # NT_WINDOWS32
        fileType=0x1,        # VFT_APP
        subtype=0x0,
        date=(0, 0),
    ),
    kids=[
        StringFileInfo([
            StringTable(
                u'080404B0',
                [
                    StringStruct(u'CompanyName', u'小囧同学'),
                    StringStruct(u'FileDescription', u'JDrop（原局域网传输助手）- 统一 WiFi（局域网）下任何两台设备自由沟通与传输文件'),
                    StringStruct(u'FileVersion', u'4.8.2.0'),
                    StringStruct(u'InternalName', u'qt_app'),
                    StringStruct(u'LegalCopyright', u'Copyright © 2026 小囧同学'),
                    StringStruct(u'OriginalFilename', u'JDrop（原局域网传输助手）_V4.8.2.exe'),
                    StringStruct(u'ProductName', u'JDrop'),
                    StringStruct(u'ProductVersion', u'4.8.2.0'),
                    StringStruct(u'Comments', u'局域网直连文件传输与消息协作，数据不出局域网'),
                ]),
        ]),
        VarFileInfo([
            VarStruct(u'Translation', [0x0804, 0x04B0])
        ]),
    ],
)
