# JDrop

> 原「局域网传输助手」—— 免服务器、免流量、开箱即用的跨平台局域网文件互传与即时通讯工具。

[![Platform](https://img.shields.io/badge/platform-Windows%20%7C%20macOS-lightgrey)]()
[![Python](https://img.shields.io/badge/python-3.13-blue)]()
[![Qt](https://img.shields.io/badge/PySide6-6.12-green)]()
[![License](https://img.shields.io/badge/license-MIT-green)]()

同一局域网内，手机、电脑之间互传文件总要借助 U 盘、聊天软件或云盘？**JDrop 让设备自动发现彼此，拖拽即传，全程不经过公网，不耗一分钱流量。**

## 功能特性

- **自动设备发现**：基于 UDP 广播自动发现在线设备，无需手动填写 IP；对畸形报文、UDP 风暴做了完整防护。
- **高速文件传输**：HTTP 流式落盘，支持文件与文件夹批量发送；512 MB 大文件接收端内存增量仅约 4 MB，实测吞吐超 150 MB/s。
- **断点续传**：传输中断自动保留 `.part` 进度，重连后续传，重复发送幂等，文件完整性以 SHA256 校验。
- **即时通讯**：设备间文字消息、表情、群发；消息支持 2 分钟内撤回，离线消息与部分投递均有明确状态回执。
- **网页分享**：可生成带签名 Token 和有效期的临时分享链接，浏览器即可下载，内置访问频率限制。
- **附件托盘**：选好的文件先进入内嵌附件托盘，支持移除、折叠、拖拽加入、发送失败自动回填。
- **精致界面**：PySide6 / Qt Widgets 构建，浅色 / 深色双主题，系统托盘状态通知，内置头像库。
- **网络诊断**：内置网络信息查看、端口冲突自动避让、防火墙检测与一键修复工具。
- **单实例运行**：同一时刻仅运行一个程序，重复启动自动聚焦已有窗口。

## 界面预览

| 消息会话 | 文件传输 |
| --- | --- |
| ![消息](tests/v480w_01_message.png) | ![传输](tests/v480w_04_transfer.png) |

| 附件托盘 | 深色模式 |
| --- | --- |
| ![附件托盘](tests/v482w_01_attach_tray.png) | ![深色](tests/v480w_04_dark_message.png) |

## 技术架构

- **语言 / 运行时**：Python 3.13
- **GUI 框架**：PySide6 6.12（Qt Widgets，纯 Qt 实现，无 Tk 残留）
- **通信协议**：UDP 设备发现 + 自研 HTTP 接口（消息、传输、撤回、网页分享）
- **安全设计**：Windows DPAPI 加密设备密钥、Token 签名与过期校验、`secrets.compare_digest` 防时序攻击
- **架构约束**：Model-View 分层 + EventBridge 事件总线，界面与传输核心解耦

## 快速开始

```bash
# 1. 安装依赖（建议 Python 3.13）
pip install -r requirements.txt

# 2. 运行
python -m src.qt_app
```

## 目录结构

```
.
├── src/            # 应用源码
│   ├── lan_core.py       # 传输核心：发现、HTTP 服务、断点续传、网页分享
│   ├── qt_app.py         # Qt 应用入口
│   ├── qt_pages_*.py     # 消息 / 设置 / 传输页面
│   ├── qt_theme.py       # 主题与深色模式
│   ├── firewall_tools.py # 防火墙检测与修复
│   └── system_info.py    # 系统与网络信息
├── resources/      # 图标、托盘图与头像资源
├── tools/          # 辅助工具
├── macos/          # macOS 打包脚本
├── tests/          # 测试脚本、验收用例与界面截图
├── build/          # PyInstaller 打包配置
└── requirements.txt
```

## 打包

Windows：

```bash
build_windows.bat
```

macOS 打包脚本见 `macos/package.py`。

## 测试

`tests/` 目录包含撤回双向集成、稳定性自查（并发 / 大文件 / 断连续传 / UDP 风暴 / 端口冲突）、架构约束检查与打包版真机验收脚本，详见 `JDrop_V4.8.2_测试报告.md`。

## 许可证

基于 [MIT License](LICENSE) 开源，欢迎自由使用与二次开发。

版权所有 © 2026 小囧同学
