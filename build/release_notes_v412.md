# JDrop V4.12.0（正式版）

## 本版变更

### 修复
- **个人中心改头像后首页不同步**：保存资料后立即重绘首页身份条的本人头像，无需重启或切页。

### 平台策略调整
- **不再提供 macOS Intel(x86_64) 版本**：自 V4.12 起 macOS 仅分发 Apple Silicon(arm64)。更新检测按 CPU 架构严格匹配，Intel Mac 检查更新时会明确提示"自 V4.12 起不再提供 Intel 版本"，不再误下 arm64 包。

### macOS 体积深度压缩（约 -68%）
- 修正打包过滤器：此前过滤器路径写错（`PySide6/Qt6/…`，真实为 `PySide6/Qt/…`），导致 QtQuick / QtQml / QtOpenGL / qmlls / Assistant.app / Designer.app / sqldrivers / qmltooling 等**从未被真正排除**，全部打进了包。现按应用实际用到的模块（QtCore/QtGui/QtWidgets/QtSvg）精确保留，其余框架、插件、工具、qml、翻译全部剔除。
- 把 universal2 二进制（含 framework 主二进制）用纯 Python 解析 Mach-O fat 头**瘦身为仅 arm64 切片**，去掉 x86_64 冗余。
- zip 压缩级别提高。
- 结果：macOS 安装包由约 **134MB → 约 41MB**。

## 发布形态
- `JDrop_V4.12.0.0_Setup.exe`（Windows x64）
- `JDrop_V4.12.0.0_macOS_arm64.zip`（Apple Silicon）
- `SHA256SUMS.txt`
- 不再包含 macOS Intel 包。

## 验证
回归 52+18+11 / 路由 29 / 安全 35 / 端到端 37 / UI 冒烟全绿；构建自检（PE 4.12.0.0 ×2 + 冷启动全页面实渲染）通过；mac 包已核验必需件齐全（cocoa 平台插件、macstyle、svg 图标引擎、jpeg/svg 图像插件、libpyside6、shiboken6、Core/Gui/Widgets/Svg 框架与绑定）且无 QtNetwork/QtQuick 等冗余。**macOS 运行时请在真机验证**（本机为 Windows，无法执行 mac .app）。

署名：小囧同学
