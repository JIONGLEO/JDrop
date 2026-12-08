# JDrop V4.11.1（正式版补丁）

## 本版修复与新增

### 自动更新彻底修复
- **Windows**：正式版只分发 `Setup.exe`（不含便携 `JDrop.exe`），旧更新器却仍按 `JDrop.exe` 下载，导致“该版本未提供 JDrop.exe 资产”而失败。现改为**按平台从 Release 真实资产名匹配**：Windows 下载 `Setup.exe` 并**静默运行安装器**完成覆盖升级（安装器自动结束旧进程、装完自动启动新版），不再因没有便携 exe 而失败。
- **macOS**：资产名不再用 tag 拼接（`v4.11` 与实际文件名里的 `V4.11.1.0` 不一致导致检测失败），改为**按 CPU 架构匹配** `arm64` / `x86_64` 的 macOS zip，检测不再出错。

### 开机自动启动（新增）
- 设置 →「外观与常驻」新增**开机自动启动**开关，**默认开启**。
- Windows 写入 `HKCU\...\CurrentVersion\Run`，macOS 写入用户级 `LaunchAgent`（无需管理员）；启动时按配置**幂等同步**。
- 开机启动时以 `--autostart` 最小化到托盘，不打扰。

## 发布形态
正式版仅分发 **Windows 安装器 + macOS 双架构**（不含便携 exe）。
- `JDrop_V4.11.1.0_Setup.exe`
- `JDrop_V4.11.1.0_macOS_arm64.zip`（Apple Silicon）
- `JDrop_V4.11.1.0_macOS_x86_64.zip`（Intel）
- `SHA256SUMS.txt`

## 验证
回归 50+18+9 / 路由 29 / 安全 35 / 端到端 37 / UI 冒烟全绿；构建自检（PE 4.11.1.0 ×2 + 冷启动实渲染）通过；mac 包已验证含 autostart.py + pick_asset + Setup 应用路径，与 Windows 一致。

署名：小囧同学
