# JDrop V4.13.1（正式版·紧急）

## 本版修复

### macOS「已损坏 / 危害安全」无法打开（P0）
V4.12–V4.13 为压缩体积，对 PySide6/shiboken 的 Mach-O 二进制做了 universal2→arm64 切片瘦身。**这会改写二进制字节，破坏其自带的代码签名**，macOS Gatekeeper 因此判定应用「已损坏」，连"右键→打开"都无法放行。

修复：**停止对任何二进制做改写**，保留轮子里原始的（universal2）已签名二进制。体积改由"依赖闭包 + 无用模块剔除"实现，仍从 134MB 降到约 **58MB**。

## 首次打开指引（未签名应用，必做一次）
若提示「已损坏 / 无法验证 / 危害安全」，任选其一放行：
1. **系统设置 → 隐私与安全性** → 底部「已阻止使用 JDrop」→ 点**仍要打开**；
2. 终端执行：`xattr -dr com.apple.quarantine "/Applications/JDrop_V4.13.1.app"`，再双击；
3. 访达中**右键 → 打开**（新版 macOS 可能已取消此入口，请用 ① 或 ②）。

> 彻底免提示需 Apple 开发者签名 + 公证（付费开发者账号），本项目暂未接入。

## 发布形态
- `JDrop_V4.13.1.0_Setup.exe`（Windows x64）
- `JDrop_V4.13.1.0_macOS_arm64.zip`（Apple Silicon，约 58MB）
- `SHA256SUMS.txt`

## 验证
回归 50+18+15、路由 29、安全 35、端到端 37、UI 冒烟全绿；构建自检 PE 4.13.1.0×2 + 冷启动实渲染通过；mac 包已核验 QtGui 等二进制为原始 universal2（magic=0xCAFEBABE，签名完好）、QtDBus 在、QtQuick 等无用模块已剔除。

署名：小囧同学
