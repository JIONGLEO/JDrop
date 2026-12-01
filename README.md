# JDrop · 局域网传输助手

> 免服务器、免流量、开箱即用的局域网文件互传与即时通讯工具。**电脑装客户端，手机扫码即用、零安装。**

[![Release](https://img.shields.io/github/v/release/JIONGLEO/JDrop)](https://github.com/JIONGLEO/JDrop/releases)
[![Platform](https://img.shields.io/badge/release-Windows%20x64-blue)]()
[![Python](https://img.shields.io/badge/python-3.13-blue)]()
[![Qt](https://img.shields.io/badge/PySide6-6.12-green)]()
[![License](https://img.shields.io/badge/license-MIT-green)]()

同一局域网内互传文件总要借助 U 盘、聊天软件或云盘？**JDrop 让电脑设备自动发现彼此，拖拽即传；手机连同一 Wi-Fi 扫码接入，浏览器就是客户端。全程不经过公网，不耗一分钱流量。**

## V4.8.3 新特性

- **手机零安装互传**：Windows 端「手机互传」生成二维码，手机（iPhone / Android / 平板）扫码打开轻量 PWA 页面，可"添加到主屏幕"当轻应用用，无需下载 App。
- **接入安全十条**：二维码短时凭证（5 分钟、单次兑换、每 IP 限流）；默认仅私有网段可访问；手机只能下载明确推送给它的文件；上传遵循电脑端三态接收策略（开放 / 询问 / 有条件，超限同样进审批）；4MiB 分块流式落盘不进内存；断线重连续传；网页设备可查看 / 断开；仅复用既有端口不关防火墙；零云端零第三方统计；界面明示 HTTP 明文边界，不虚假宣称加密。
- **对端版本与平台可见**：聊天窗口标题显示对方「在线 · Windows / macOS · V4.x.x · IP」，旧版本对端显示"未知平台"。
- **应用内自动更新**：启动后检查 GitHub Releases，发现新版弹窗确认 → 下载 → SHA256 校验 → 启动器覆盖安装并重启。便携版 / 源码运行只提示跳转 Release 页，不覆盖文件。
- **安装器 + 启动器架构**：`JDrop_V4.8.3_Setup.exe` 安装到 `E:\JDropanzhuang`（可改路径，免管理员），生成桌面 / 开始菜单快捷方式；快捷方式指向 `JDropLauncher.exe`，启动前自动补完未完成的更新（断电安全）。

## 功能特性

- **自动设备发现**：UDP 广播自动发现在线设备，无需手填 IP；对畸形报文、UDP 风暴完整防护。
- **高速文件传输**：HTTP 流式落盘，文件与文件夹批量发送；512 MB 大文件接收端内存增量约 4 MB，实测吞吐超 150 MB/s。
- **断点续传**：中断保留 `.part` 进度，重连续传，重复发送幂等，SHA256 完整性校验（桌面端与手机端一致）。
- **即时通讯**：设备间文字、表情、群发；2 分钟内撤回，离线消息与部分投递有明确回执；网页设备会话同样进入聊天列表。
- **网页分享**：带签名 Token 和有效期的临时分享链接，内置访问频率限制。
- **附件托盘**：文件先进内嵌托盘，可移除、折叠、拖拽加入、失败自动回填。
- **精致界面**：PySide6 / Qt Widgets，浅色 / 深色双主题，托盘通知，内置头像库。
- **网络诊断**：网络信息、端口冲突避让、防火墙检测与修复工具。
- **单实例运行**：重复启动自动聚焦已有窗口。

## 界面预览

| 手机扫码接入 | 网页设备会话 |
| --- | --- |
| ![二维码](tests/v483w_01_mobile_qr.png) | ![网页会话](tests/v483w_03_web_chat.png) |

| 对端版本与平台 | 应用内更新 |
| --- | --- |
| ![平台](tests/v483w_04_peer_platform.png) | ![更新](tests/v483w_07_update_dialog.png) |

| 消息会话 | 文件传输 |
| --- | --- |
| ![消息](tests/v480w_01_message.png) | ![传输](tests/v480w_04_transfer.png) |

| 附件托盘 | 深色模式 |
| --- | --- |
| ![托盘](tests/v480w_03_tray.png) | ![深色](tests/v480w_06_dark.png) |

## 下载与安装

前往 [Releases](https://github.com/JIONGLEO/JDrop/releases) 下载：

- **`JDrop_V4.8.3_Setup.exe`**（推荐）：安装器，默认装到 `E:\JDropanzhuang`，生成快捷方式，后续版本应用内覆盖更新。
- **`JDrop.exe`**：便携版，双击即用（便携版不自动覆盖更新，仅提示新版）。

**手机接入**：电脑端 设置 → 局域网设备 → 「手机互传」→ 手机连同一 Wi-Fi 扫码。手机浏览器打开后可"添加到主屏幕"。首次接入需在电脑端确认（取决于接收策略）。

> Windows SmartScreen 可能提示未知发布者，选择"仍要运行"。macOS 自 V4.8.3 起不再发行打包版，可从源码运行（`python -m src.qt_app`），协议与 Windows 完全互通。

## 从源码运行

```bash
# Python 3.13 x64
pip install -r requirements.txt
python -m src.qt_app
```

## 构建（仅 Windows）

```bat
build_windows.bat
:: 依次产出 dist\JDrop.exe → dist\JDropLauncher.exe → dist\JDrop_V4.8.3_Setup.exe
```

## 技术架构

- **GUI**：PySide6 6.12 / Qt Widgets，纯 Model-View（QAbstractListModel + QListView），事件经 Qt Signal 泵入 UI 线程；后端 `lan_core` 零 GUI 依赖。
- **发现协议**：UDP 39876 广播（64KB 报文上限、字段长度上限、每 IP 限流、UDP 风暴熔断），报文本版本起携带 `platform` 字段。
- **传输协议**：HTTP（8765 起自动避让），`.part` 流式落盘 + SHA256 校验 + 断点续传 + 配额管理。
- **手机接入**：`/m` PWA 单页（原生 JS，无框架无 CDN）+ `/api/m/*` 会话化接口；会话 token 只存 SHA256、绑定接入 IP、7 天闲置过期；上传 4MiB 分片幂等续传，复用桌面审批台账。
- **更新链路**：GitHub Releases API → 版本比较 → 资产下载 → SHA256SUMS 校验 → `pending.json` + 启动器原子替换（失败回滚）。
- **安全默认**：三态接收策略（开放 / 询问 / 有条件）、分享链接签名限时、网页接口限流、移动接入默认仅私有网段。
- **打包**：PyInstaller onefile ×3（主程序 / 启动器 / 安装器），显式排除 tkinter，启动器与安装器纯标准库。

## 项目结构

```
src/            应用源码（GUI + 后端 + 移动接入 + 更新 + 启动器/安装器）
resources/      图标资源
tests/          验收测试与 UI 截图
build/          PyInstaller spec ×3 与版本资源
```

## 已知限制

- 手机接入为 HTTP 明文（局域网内），不提供虚假的"加密"承诺；跨网段 / 公网场景请勿使用。
- 手机无法被 UDP 发现，方向为"手机扫码连电脑"；电脑之间仍自动发现。
- iOS PWA 无推送通知；后台切走时上传暂停，回前台自动续传。

## License

[MIT](LICENSE) © 2026 JIONGLEO
