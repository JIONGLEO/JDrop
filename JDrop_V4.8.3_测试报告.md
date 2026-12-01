# JDrop · 局域网传输助手 V4.8.3 测试报告

- 日期：2026-12-01
- 环境：Windows 本机 LEO-JC ｜ Python 3.13 x64 ｜ PySide6 6.12.0 ｜ PyInstaller 6.22.3
- 发布：https://github.com/JIONGLEO/JDrop/releases/tag/v4.8.3 （commit 765db0a，tag v4.8.3）

## 一、验收总览

| 套件 | 结果 | 说明 |
| --- | --- | --- |
| 架构约束 qt_arch_check | 6/6 | 零 Tk、后端零 GUI、Model-View、Signal 事件桥 |
| 后端安全/续传/策略 mobile_web_v483 | 48/48 | 移动接入十条安全要求、三态策略、分块续传、更新链路 mock、启动器覆盖 |
| UI 验收 qt_v483_check（offscreen） | 16/16 | 命名、二维码、网页设备、版本平台标题、更新面板/弹窗、深色 |
| UI 冒烟 qt_smoke480 | 通过 | 三页×两主题渲染、截图、数据完整性 |
| 打包真机 exe_accept483 | 20/20 | 静默安装、冷启动、零 Tk、单实例、启动器拉起、覆盖更新、SHA 拒绝 |

## 二、移动接入十条安全要求对照

| 要求 | 实现 | 验证 |
| --- | --- | --- |
| 二维码短时凭证免注册 | 接入码 5 分钟有效、单次兑换、每 IP 每分钟 10 次限流 | M1 系列 |
| 默认仅指定局域网 | 私有网段校验（10/172.16/192.168/127），非私网直接拒绝 | M2 |
| 只能下载明确发送给自己的文件 | 发件箱按会话隔离，download 校验会话归属 | M3 |
| 遵循电脑端三态接收策略 | 复用 decide_policy；ask/超限进桌面审批台账，手机轮询状态 | M4 |
| 大文件分块不进内存 | 4MiB 分片流式 .part；64MB 上传 RSS 增量 4.1MB | M5 |
| 断线恢复续传 | init 返回 offset，重复分片幂等 duplicate，finish SHA256 | M6 |
| 设备可查看/断开 | 设置页与二维码弹窗会话列表，revoke 即断 | M7 / UI |
| 仅开放必要端口不关防火墙 | 复用既有 HTTP 端口，无新增监听、无防火墙操作 | M8 |
| 不上传云端不引第三方统计 | 纯局域网，页面零外链零 CDN | M9 |
| 明示 HTTP/HTTPS 差异 | 配对页与二维码弹窗均有明文警示，不宣称加密 | M9 / UI |

## 三、打包真机验收明细（exe_accept483）

- A 静默安装：`--silent --dir` 释放 JDrop.exe / JDropLauncher.exe / install.json，rc=0。
- B 主程序：冷启动 2.60s；窗口标题「JDrop · 局域网传输助手」；Qt6120 窗口类；运行时零 Tk DLL；第二实例自动退出（rc=0）；退出无残留。
- C 启动器：快捷方式入口拉起主窗口 3.63s，标题正确。
- D 覆盖更新：pending.json 提供 SHA256 → 原子覆盖成功、staged/pending/.old 全清理；SHA 不符拒绝替换且原文件不变。

## 四、产物

| 文件 | 体积 | SHA256 |
| --- | --- | --- |
| JDrop.exe（便携版） | 28.5 MB | e294bbf1dcf2959a989c7ae77dedd961987e15fe9ab1d471d69907d11494f1c8 |
| JDropLauncher.exe（启动器） | 7.3 MB | 随安装器内嵌分发 |
| JDrop_V4.8.3_Setup.exe（安装器） | 42.7 MB | a05f23dd8f38cec2fb01384ba032bd7a90de45af62c5091a1f184855b5ef86c9 |

本机已正式安装到 `E:\JDropanzhuang`，桌面 / 开始菜单快捷方式已生成并启动验证。

## 五、已知限制

- 手机接入为局域网 HTTP 明文，界面已明示，不宣称加密。
- 手机无法被 UDP 发现，方向为手机扫码连电脑。
- iOS PWA 无推送；后台切走上传暂停，回前台自动续传。
- macOS 自本版起不发行打包版，源码运行协议互通。
