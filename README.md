# JDrop · 局域网传输助手

> 免服务器、免流量、开箱即用的局域网文件互传与即时通讯工具。**电脑装客户端，手机扫码即用、零安装。**

[![Release](https://img.shields.io/github/v/release/JIONGLEO/JDrop)](https://github.com/JIONGLEO/JDrop/releases)
[![Platform](https://img.shields.io/badge/release-Windows%20x64%20(macOS%20stay%204.8.4)-blue)]()
[![Python](https://img.shields.io/badge/python-3.13-blue)]()
[![Qt](https://img.shields.io/badge/PySide6-6.12-green)]()
[![License](https://img.shields.io/badge/license-MIT-green)]()

同一局域网内互传文件总要借助 U 盘、聊天软件或云盘？**JDrop 让电脑设备自动发现彼此，拖拽即传；手机连同一 Wi-Fi 扫码接入，浏览器就是客户端。全程不经过公网，不耗一分钱流量。**

## V4.9.1 修复

- **深色主题白块修复**：深色下设备列表、设置、会话管理等滚动区域不再残留白色底块，全界面统一暗色层级（二维码白底为扫码必需，保留）。
- **提示位置优化**：toast 改顶部居中，不再遮挡底部"正在传输"进度与取消按钮。

## V4.9 新特性

- **传输首页（文件优先）**：打开即见常驻真实二维码 + 发送工作台——拖入/选择文件、多选在线设备、一键发送；接收请求首页接受/拒绝；正在传输进度与取消；导航精简为 传输 / 记录 / 设置，记录页统一搜索、重试、打开目录。
- **长期设备身份**：手机重复扫码、刷新、关浏览器重开、断网重连、网关重启都恢复原设备，不再产生重复成员；支持凭证轮换、吊销、忘记设备；旧版数据可重入迁移并自动备份。
- **统一设备网络与跨网关互传**：网页端是完整轻量传输客户端，自动列出同局域网全部已接入设备（其他手机、平板、Mac/Linux/Windows 浏览器、原生电脑）；网关间 HMAC 签名控制通道同步目录，流式暂存中继实现 手机↔手机、手机↔非接入电脑 等六路径互传；网关信任桌面一次确认、后续记忆。
- **跨网关身份恢复**：原已授权页面生成一次性恢复码，换网关后 device_id 不变、旧凭证立即失效、历史与待领取保留。
- **安全加固**：Host/Origin 校验（防 DNS rebinding / 跨站）、网关签名时间窗 + nonce 防重放、暂存按任务隔离 + 配额预检 + 过期/取消清理；上传至网关 ≠ 接收完成，下载确认后才标记完成。
- **更新链路成熟化**：应用更新前等待传输完成；覆盖后启动健康检查，失败自动回滚旧版；SHA256SUMS 缺失或不符拒绝安装。
- **发布范围**：本版仅发布 Windows x64 包；macOS 停留 V4.8.4（协议互通不受影响）。

## V4.8.4 引入（延续）

- **安装体验重做（Windows）**：唯一分发产物 `JDrop_V4.8.4_Setup.exe`（Inno Setup 标准向导）。双击 → 选目录 → 安装 → 自动启动，一步到位；自动检测并关闭运行中的旧版后覆盖安装，聊天记录与接收文件完整保留；附带标准卸载项。
- **手机互传快捷化**：消息页左上角「手机互传」按钮随手开二维码；手机扫码接入后**自动切到消息页并选中该手机会话**，不用再去列表里找；托盘通知点击直达窗口。
- **双平台交付**：Windows x64 安装器 + macOS 原生 .app（Apple Silicon / Intel，内含 Python 3.13 运行时与 PySide6，解压即用），协议与功能完全一致。
- **应用内更新**：启动静默检查 GitHub Releases，弹窗确认 → 下载 → SHA256 校验 → 启动器覆盖安装并重启；Windows 安装版自本版起可完整走通软件内升级。

## V4.8.3 引入（延续）

- **手机零安装互传（PWA）**：桌面端生成二维码，手机扫码打开轻量网页即可收发文件，可"添加到主屏幕"当轻应用。
- **接入安全十条**：5 分钟单次兑换接入码 + 每 IP 限流；默认仅私有网段；只能下载明确推送给本会话的文件；上传遵循电脑端三态接收策略（开放 / 询问 / 有条件）；4MiB 分块流式落盘；断线续传；网页设备可查看 / 断开；仅复用既有端口不关防火墙；零云端零统计；界面明示 HTTP 明文边界。
- **对端版本与平台可见**：聊天窗标题显示「在线 · Windows / macOS · V4.x.x · IP」。
- **安装器 + 启动器架构**：快捷方式指向 `JDropLauncher.exe`，启动前自动补完断电遗留的更新。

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

## 下载与安装

前往 [Releases](https://github.com/JIONGLEO/JDrop/releases) 下载：

### Windows（x64）

**`JDrop_V4.9.1_Setup.exe`** —— 唯一需要下载的文件。双击运行标准安装向导，默认装到 `E:\JDropanzhuang`（可改路径，免管理员），完成后自动启动并生成桌面 / 开始菜单快捷方式。覆盖安装不影响聊天记录与接收文件；后续版本在软件内「设置 → 关于 → 检查更新」一键升级。

> Release 中的 `JDrop.exe` 资产仅供应用内更新链路下载使用，日常安装请只用 Setup。SmartScreen 可能提示未知发布者，选择"仍要运行"。

### macOS（14.0+，停留 V4.8.4）

- **`JDrop_V4.8.4_macOS_arm64.zip`**（Apple Silicon）
- **`JDrop_V4.8.4_macOS_x86_64.zip`**（Intel）

解压得到 `JDrop_V4.8.4.app`，拖入「应用程序」即可。首次打开请**右键 → 打开**（未签名应用的安全提示）。应用内置 Python 3.13 运行时与 PySide6，无需安装任何依赖。macOS 版与 Windows 版协议完全互通（V4.9 的跨网关互传对 Mac 浏览器同样生效）；macOS 原生包自 V4.9 起暂停更新，停留在 V4.8.4。

**手机接入**：电脑端传输首页右侧常驻二维码（或托盘「手机互传」）→ 手机连同一 Wi-Fi 扫码，直接进入网页传输首页并看到全部可达设备。手机浏览器打开后可"添加到主屏幕"。

## 从源码运行

```bash
# Python 3.13（Windows / macOS 通用）
pip install -r requirements.txt
python -m src.qt_app
```

## 构建

```bat
:: Windows：主程序 → 启动器 → Inno Setup 安装器
build_windows.bat
```

```bash
# macOS：组装原生运行时 .app（依赖预置于 build/mac/deps）
python macos/package.py arm64
python macos/package.py x86_64
```

## 技术架构

- **GUI**：PySide6 6.12 / Qt Widgets，纯 Model-View（QAbstractListModel + QListView），事件经 Qt Signal 泵入 UI 线程；后端 `lan_core` 零 GUI 依赖。
- **发现协议**：UDP 39876 广播（64KB 报文上限、字段长度上限、每 IP 限流、UDP 风暴熔断），报文携带 `platform` 字段。
- **传输协议**：HTTP（8765 起自动避让），`.part` 流式落盘 + SHA256 校验 + 断点续传 + 配额管理。
- **手机接入**：`/m` PWA 单页（原生 JS，无框架无 CDN）+ `/api/m/*` 会话化接口；长期 device_id 与短期会话分离，凭证只存 SHA256、支持轮换/吊销/恢复码；上传 4MiB 分片幂等续传，复用桌面审批台账；统一设备目录与跨网关路由见 `device_registry / transfer_router / gateway_link`。
- **更新链路**：GitHub Releases API → 版本比较 → 资产下载 → SHA256SUMS 校验 → `pending.json` + 启动器原子替换（等待传输完成、备份旧版、启动健康检查、失败回滚）。
- **安全默认**：三态接收策略（开放 / 询问 / 有条件）、Host/Origin 校验、网关 HMAC 签名 + 时间窗 + nonce、分享链接签名限时、网页接口限流、移动接入默认仅私有网段。
- **打包**：Windows 为 PyInstaller onefile ×2（主程序 / 启动器）+ Inno Setup 安装器；macOS 为 python-build-standalone 原生运行时 + 官方 universal2 轮子组装的 .app，脚本启动器。显式排除 tkinter。

## 项目结构

```
src/            应用源码（GUI + 后端 + 移动接入 + 更新 + 启动器）
resources/      图标资源
tests/          验收测试与 UI 截图
build/          PyInstaller spec、Inno 脚本、mac 组装依赖
macos/          macOS .app 组装脚本
```

## 已知限制

- 手机接入为 HTTP 明文（局域网内），不提供虚假的"加密"承诺；跨网段 / 公网场景请勿使用。
- 手机无法被 UDP 发现，方向为"手机扫码连电脑"；电脑之间仍自动发现。
- iOS PWA 无推送通知；后台切走时上传暂停，回前台自动续传。
- macOS 包未签名，首次打开需右键 → 打开；macOS 应用内更新仅提示，覆盖安装需手动下载新版。

## License

[MIT](LICENSE) © 2026 JIONGLEO
