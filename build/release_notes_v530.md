## JDrop V5.3.0

主线：**传输稳定性 → 撤回/停止/取消闭环 → 手机传输页重做 → 桌面 UI 重构**。按 `JDrop_V5.3_升级点方案.md` 的 50 项升级点全量实施并自检，不堆叠新功能，专注修「可控性、稳定性、一致性、桌面质感」。

### 控制面与取消/停止/撤回

- 新增统一状态机 `core/state_machine.py` 与终态闸门：桌面直传、网关暂存、跨网关中继、手机上传共用一套状态迁移，迟到事件和重复 `task_update` 不再把「已取消 / 已停止接收」覆写回「传输中」。
- 新增双向取消端点 `POST /api/transfer/cancel`：发送端取消即时通知接收端停止读取、写入 `.part` 偏移、释放配额并推 `incoming_end(reason="cancelled")`；接收端停止回 `409`/收口，对方立即中断。
- 接收中任务从「接收中」纯标签改为「停止接收」按钮；进度 >50% 或文件 >100MiB 弹二次确认，说明可从断点续传。
- `CancelToken` 贯穿发送 worker、瞬态退避、暂停等待、网关中继与接收读循环，0.5 秒内响应中断；旧 5.2 对端无取消端点时按 `legacy_peer` 安全降级。
- 撤回状态机闭环：5 分钟 TTL、`file_id + sender_id` 去重、过期自动清理；最终结果经 `/api/recall/callback` 回传发送方；待确认状态支持「撤销撤回请求」。

### 传输稳定性

- 接收端中断快收口：读超时与哈希汇合由 120 秒降至 15 秒，异常即置 `hash_stop`、写偏移、释放配额。
- 端到端 `ProgressWatchdog`：无进展超 `max(30s, 4×实测块耗时)` 主动判定僵死并触发受控续传。
- 按实测吞吐自适应 1 / 4 / 8 MiB 分块，可在设置中锁定；发送连接加超时与存活检查。
- 网关 `native-local` 分支由整文件拷贝改为 4 MiB 流式分块 + 磁盘空间预检 + 可中断；跨网关取消按 `target` 聚合传播并清理 outbox。
- 桌面与手机 `.part` 统一锁键与元数据格式；手机轮询改为 2s → 10s → 30s 渐进降频，页面隐藏或全部终态即停止。

### 手机传输页重做

- 由纵向卡片墙改为底部四 Tab 原生 App 式页面（传输 / 发送 / 接收 / 我的）+ 任务详情抽屉、扫码接入抽屉；沿用品牌蓝 `#007AFF` / 暗色 `#0A84FF`，8px 网格、44px 热区、safe-area、无 emoji。
- 上传引擎改为 `AbortController` + 单任务代次锁（`run.gen`）+ 最多 5 次有限退避重试（封顶 16s），删除旧版每 3 秒无限递归 `retry()`；单片超时按实测速率 20~90s 自适应。
- 新增 `/api/m/upload/cancel` 与 `/api/m/upload/status`：取消即时释放登记、配额与 `.part`，孤儿清理由 6 小时缩至 30 分钟；状态返回分片位图、服务端偏移与最后心跳。
- 刷新后按内容指纹（名称/大小/修改时间/前 64KiB 摘要）绑定续传，避免选错文件污染 `.part`；下载支持进度与 `AbortController` 取消，仅在完整读完后 `mark_fetched`。
- 桌面「手机互传」弹窗同步增加「手机在途任务」面板，可实时查看手机上传进度并直接停止上传。

### 桌面 UI 重构

- 主色归一回 `#007AFF`（深色 `#0A84FF`），与 Logo、手机端、品牌母版一致；设计系统 v3 紧凑密度、4/6/8 圆角、发丝分隔线。
- 主窗口改为六层桌面软件框架：顶部命令栏（`Ctrl+K` 命令面板）、左侧可折叠导航、中央工作区、右侧详情面板、底部状态栏、窗口几何记忆；补回 Windows 任务栏进度、跳转列表与 `Ctrl+Alt+J` 全局热键。
- 首页新增 7 列发送队列表格，QR 默认折叠为按需抽屉；记录页单行工具栏 + 列头 + 批量停止/删除/导出；设备页属性面板 + 列表/网格切换；设置页真实应用/撤销快照条。
- 更新日志保持逐条分行、只上下滑动（不回退 U-40）；light/dark 四页截图固化在 `tests/shots/v530/`。

### 验证

- 全量回归门禁 `tests/run_all.py`：20 项脚本全绿（含历史 `regression_v4134` ~ `regression_v520`、`smoke_v4132`、`security_v49`、`routing_v49`、`check_globals`、`qt_arch_check`）。
- V5.3 专项 `regression_v530.py`：50 项升级点自检 + 24 场景取消/停止/撤回矩阵 + 缺陷检查，共 87 项通过、0 失败。
- 手机端 Node 行为回归 `regression_v530_mobile.js`：22 PASS / 0 FAIL。
- UI 截图检查 `ui_v530_check.py`：ERRORS=0，生成 10 张 light/dark 截图。
- Windows 打包自检：JDrop.exe / JDropLauncher.exe PE 版本 `5.3.0.0`，`--selftest-ui` 冷启动 `rc=0`。
- macOS Apple Silicon arm64 包由 `macos/package.py arm64` 组装并通过 `verify_package`（含 `mobile_v3.html`、V5.3 控制面模块与 `KERNEL_IMPORT_OK`）；按不购代码签名证书的约定保持未签名分发，如需公证须在 Apple Silicon Mac 上执行 `build/build_macos_arm64.sh` 并配置 Developer ID 与 notarytool。未在 Mac 实机运行。
- 吞吐量沿用 V5.2 双网关 64 MiB 三轮基准（36.52 / 39.52 / 36.93 MiB/s）；本版未改变底层 TCP 协议与 4 MiB 分块语义，仅增加取消/看门狗控制面与流式化暂存，实际局域网速度取决于设备与网络。

### 资产与兼容性

- Windows：`JDrop_V5.3.0.0_Setup.exe` —— 标准安装向导，可选择安装目录与快捷方式，支持覆盖安装，仅分发 Setup.exe。
- macOS 14+ Apple Silicon：`JDrop_V5.3.0.0_macOS_arm64.zip`（不提供 Intel x86_64 版）。
- 校验和见 `SHA256SUMS.txt`。与 V5.2 双向协议兼容；旧对端缺少新端点时自动降级到本地收口。
