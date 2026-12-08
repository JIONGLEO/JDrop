# JDrop V4.13.0（正式版·紧急）

## 本版修复

### macOS 无法启动（P0）
V4.12 的体积裁剪误删了 **QtDBus 框架**——而 `QtGui.framework` 在 macOS 上链接 QtDBus，缺失导致平台插件加载失败、.app 打不开。

修复方式不再靠人工清单：打包时**解析 Mach-O 依赖闭包**（从 QtCore/QtGui/QtWidgets/QtSvg 与保留插件出发，沿 `LC_LOAD_DYLIB` 递归收集被引用的 Qt 框架），自动补齐 QtDBus 等隐式依赖，同时继续剔除真正无用的 QtQuick/QtQml/QtOpenGL/qmlls 等。macOS 包仍保持约 **42MB**。

### 设置头像后首页不同步（P0）
点击头像即刻持久化并广播、立即重绘首页身份条的本人头像，不再依赖单独点击"保存资料"。

## 发布形态
- `JDrop_V4.13.0.0_Setup.exe`（Windows x64）
- `JDrop_V4.13.0.0_macOS_arm64.zip`（Apple Silicon）
- `SHA256SUMS.txt`

## 验证
回归 50+18+15（含 mac 依赖闭包专项：QtDBus 必在、QtQuick 必不在）、路由 29、安全 35、端到端 37、UI 冒烟全绿；构建自检 PE 4.13.0.0×2 + 冷启动实渲染通过；mac 包已核验含 QtDBus.framework、无 QtQuick。**macOS 请在真机验证能否正常打开**。

署名：小囧同学
