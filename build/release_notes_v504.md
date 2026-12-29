# JDrop V5.0.4 更新说明

发布日期：2026-12-29

彻底修好记录页的加载失败问题（承接 5.0.3）。

## 修复：记录页「记录加载失败：'str' object cannot be interpreted as an integer」
- 5.0.3 让记录页在数据异常时不再错误地显示聊天记录，但你的真实数据里仍触发加载失败——根因是**任务/台账把 size、done_bytes、speed、updated/created 时间戳存成了字符串**，而 `time.localtime(字符串)` 会直接抛错。
- 本版新增安全数值转换 `_as_num`，`_active_rows` / `_failed_rows` 全部改用：字符串型大小/时间戳会被安全解析，非法值回退默认，**记录页不再进入错误态，文件列表正常显示**。
- 一并加固：接收/发送台账行对字符串型 size / ts_epoch 免疫；消息气泡绘制的 ts / unread 字段加异常兜底，避免个别脏记录导致整行不画。

## 下载
- Windows：`JDrop_V5.0.4.0_Setup.exe`
- macOS（Apple 芯片 M 系列）：`JDrop_V5.0.4.0_macOS_arm64.zip`
- 校验：`SHA256SUMS.txt`

## 测试与构建
- 专项回归 regression_v504：13 / 0——用「字符串 size/时间戳的脏任务」真实复现，确认记录页正常加载、脏记录被安全计入、不再出现错误态。
- 全库存量回归 15 套全绿。
- Windows 构建自检：PE 5.0.4.0 ×2，打包 EXE 冷启动 selftest-ui 渲染 OK。
- macOS 发版门禁：`VERIFY_OK KERNEL_IMPORT_OK V5.0.4 core=15 net=4`。

> 如果你之前升级到 5.0.3 后记录页显示「记录加载失败」，装 5.0.4 即可正常。
