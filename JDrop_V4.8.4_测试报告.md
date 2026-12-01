# JDrop · 局域网传输助手 V4.8.4 测试报告

- 日期：2026-12-01
- 环境：Windows 本机 LEO-JC ｜ Python 3.13 x64 ｜ PySide6 6.12.0 ｜ PyInstaller 6.22.3 ｜ Inno Setup 6.7.4
- 交付：Windows x64 安装器 + macOS arm64 / x86_64 原生 .app（双平台）

## 一、验收总览

| 套件 | 结果 | 说明 |
| --- | --- | --- |
| 架构约束 qt_arch_check | 6/6 | 零 Tk、后端零 GUI、Model-View、Signal 事件桥 |
| 后端安全/续传/策略 mobile_web_v483 | 48/48 | 移动接入十条安全要求、三态策略、分块续传、更新链路、启动器覆盖 |
| UI 验收 qt_v484_check（offscreen） | 9/9 | 版本命名、通信栏手机按钮、接入自动切页选中会话、深色 |
| Windows 真机 exe_accept484 | 19/19 | Inno 静默覆盖升级、GUI 向导、冷启动、零 Tk、单实例、覆盖更新、SHA 拒绝 |
| macOS 包结构校验 | 通过 | 4080 条目；Info.plist / 可执行启动器 / Python 3.13 运行时 / QtCore·QtWidgets·QtSvg / cocoa 平台插件 / pillow / segno / 全部源码齐全 |

## 二、本版关键改进验证

### 1. 安装体验（单 exe 双击即装即用）
- Inno Setup 标准向导：双击 → 选目录（默认 E:\JDropanzhuang）→ 安装 → 自动启动；GUI 冒烟 0.47s 出窗。
- 覆盖升级实测：运行中的 4.8.3 被安装器自动关闭（先礼后兵：WM_CLOSE → 强杀兜底），静默升级 rc=0，文件版本 4.8.4.0，桌面快捷方式指向启动器。
- 标准卸载项已注册；用户数据（user_data）与安装目录分离，覆盖/卸载不受影响。

### 2. 手机互传快捷化
- 消息页左上角「手机互传」按钮，点击即开二维码弹窗（浅色/深色均验证）。
- 手机扫码接入 → 自动切到消息页并选中该手机会话（offscreen 实测 index=0、selected=web:<sid>）。
- 托盘通知点击直达窗口（messageClicked → show_front）。

### 3. 应用内更新
- 版本比较 / 检测事件 / 下载校验 mock 套件通过（U1/U2）。
- **真实链路实测（update_live484）**：从 GitHub Release v4.8.4 真实下载 JDrop.exe（29,893,122 字节），SHA256 与发布的 SHA256SUMS.txt 完全一致（aa87f594…309e3），UPDATE_LIVE_OK。

### 4. 双平台交付
- macOS 包为「原生运行时 + 脚本启动器」组装：python-build-standalone 3.13.18（arm64/x86_64）+ PySide6-Essentials 6.12.0 universal2 官方轮子 + pillow 对应架构轮子 + segno。
- LSMinimumSystemVersion 14.0；启动器 0o755；bundle id com.xiaojiong.jdrop。
- 未在真实 macOS 上运行验证（MacBook 离线）；结构校验通过，首次打开需右键 → 打开（未签名）。

## 三、产物与 SHA256

| 文件 | 体积 | SHA256 |
| --- | --- | --- |
| JDrop_V4.8.4_Setup.exe | 30.6 MB | 91bebe8844d632de242d7d3f27fea4dede6e45f837551bfaea1c52a7bb621b38 |
| JDrop.exe（更新链路资产） | 28.5 MB | aa87f5940b860e6e96601d89258232c25c5de8722037a25d217cd4dc3c4309e3 |
| JDrop_V4.8.4_macOS_arm64.zip | 139.5 MB | 648616f4b81fff2dd89fd83af239ee398f83453308e2321879e7d44c7e9f1e35 |
| JDrop_V4.8.4_macOS_x86_64.zip | 140.0 MB | e9150000ba44d9ede8251724b26f0f658627198a318d4f00692e87bd3b9d5d59 |

本机已覆盖升级到 `E:\JDropanzhuang`（4.8.4.0），快捷方式沿用并指向启动器，新版已启动验证。

## 四、已知限制

- macOS 包未签名、未真机运行验证；macOS 应用内更新仅提示新版，需手动下载覆盖。
- 手机接入为局域网 HTTP 明文，界面已明示。
- 安装器强杀兜底会中断进行中的传输（.part 续传机制保证重传不丢进度）。
