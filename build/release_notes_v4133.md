# JDrop V4.13.3（正式版）

**主题：UI 统一化 · 彻底去 Tk · 架构瘦身 · 安装包正规化**

本版不新增传输协议，重点是把「几个页面长得不一样」「仓库里还压着一堆没人用的代码」「安装体验不像正常软件」这三件事一次性收掉。

---

## 一、UI 统一（视觉基准：设置页）

### 1. 新增尺寸体系

此前颜色令牌做得规范（35 个语义键、明暗两套对齐），但**尺寸完全没有体系**：字号 9~22px 全靠 200 行 QSS 里手写，页面 `setSpacing()` 有 8 种取值、`setContentsMargins()` 22 处 15 种组合，四个页面三种根边距。

现在 `qt_theme.py` 定义唯一刻度：

| 类别 | 令牌 |
|---|---|
| 字号 | `FONT_XS/SM/BASE/MD/LG/XL` = 11/12/13/15/18/22 px |
| 间距 | `SP_1..SP_7` = 4/8/12/16/20/24/32 |
| 页面骨架 | `PAGE_PAD_H=24`、`PAGE_PAD_V=20`、`PAGE_GAP=16`、`HEADER_H=48` |
| 圆角 / 控件高 | `R_SM/MD/LG`、`H_BTN/H_INPUT/H_ROW/H_ITEM` |

四个功能页根边距统一为 24/20、区块间距统一 16；QSS 中的字号与圆角改为引用令牌，改一处全站同步。

### 2. 组件与骨架收编

- **合并重复的 `SettingRow`**：设备页自己写了一份 `SettingRow(QFrame)`，与共用库 `qt_widgets.SettingRow(QWidget)` 并存，导致设置页与设备页行高、副标题字号不一致。现统一走共用版。
- 新增 `Card` / `SectionHeader` / `PageHeader` / `StatusDot`，以及 `PageScaffold`（单列页）/ `RailScaffold`（导轨页）。
- 页面不再裸造 `qrcard`、`webcard`、`reqcard`、`sechdr`、`sec_title`、`sec_badge` 等一次性容器名。

### 3. 内联样式归零

四个功能页的 `setStyleSheet` 从 **22 处降到 0**：

- 状态色、卡片描边、选中态全部收进按主题生成的全局 QSS；
- 选中/离线改用 Qt 动态属性（`selected="true"` / `offline="true"` / `accent="warn"`），不再运行时拼样式字符串；
- 修掉 3 处绕过深浅主题的硬编码颜色（`#B7791F`、`#16A34A`、`#D64545`）；
- 二维码白底保留为**有意的例外**（扫码必须纯白），令牌化并注明。

### 4. 视觉验证

用项目自带的 `--selftest-ui` 在离屏模式下**实际渲染了四个页面**，逐张核对：卡片对齐、无控件重叠、无文字截断、导轨与内容区对齐。截图在 `tests/shots/v4133/`。

> 注：离屏环境缺中文字体，截图里的中文显示为方块，是渲染环境问题，不是程序问题；真机用 `Microsoft YaHei UI` 正常显示。

---

## 二、全面去 Tk（正式版本来就是 Qt）

**正式版 UI 一直是 Qt**（入口 `src/qt_app.py`）。仓库里的 Tkinter 代码是零引用的历史遗留，这次删干净：

| 文件 | 体积 | 说明 |
|---|---:|---|
| `lan_drop.py` | 381.8 KB | 8129 行 Tkinter 旧 UI，零引用 |
| `flat_widgets.py` | 51.0 KB | 只被 `lan_drop` 引用 |
| `ui_components.py` | 19.1 KB | 只被 `lan_drop` 引用 |
| `ui_icons.py` | 11.3 KB | 只被 `lan_drop` 引用 |
| `qt_pages_message.py` | 45.2 KB | 对话功能撤除后的零引用 Qt 页面 |
| `qt_chat_model.py` | 19.3 KB | 只被上面那个页面引用 |

合计 **约 528 KB 死代码**。

同时补上真正的漏洞：`tests/qt_arch_check.py` 此前只扫 `qt_*.py` 和 `lan_core.py`，上述 6 个文件全在扫描范围外，所以「源码零 Tk」这句宣称三个版本都没被真正验证。现在扫描范围扩大到 `core/` + `net/` 共 32 个文件，并断言这 6 个文件必须不存在。

测试目录也做了归类：96 个 Tk 时代的一次性脚本 → `tests/legacy/`，145 张历史截图 → `tests/legacy/shots/`，根目录只留 5 个基线用例。

> 一处更正：上一版方案里说「spec 仍在 hiddenimports 打包 tkinter」是误读——那行在 `excludes` 里。实测发布包 161 个顶层条目中没有 tcl/tk 二进制，Tk 运行时本来就没被打进去。真实问题只是**源码文件没删 + 检查脚本没扫到**。

---

## 三、`lan_core.py` 拆分

5049 行的上帝模块拆成 16 个模块，`lan_core.py` 只剩 **63 行再导出门面**，外部 `import lan_core` 的调用点**一行都不用改**。

```
core/  constants  changelog  jsonstore  config  util  identity
       discovery  quota  grants  tasks  fs  messages  runtime  base
net/   files  server  sender
```

- 按 AST 取顶层节点边界机械切片，**函数体逐字节照搬**，不改一行逻辑；
- 模块级可变状态跟着 `global` 声明走（`_crash_log_count`→util、`_IDENTITY_CACHE`→identity、`_part_sweeper_started`→files）；
- 拆环：`local_day_str` / `http_post_json` / `split_graphemes` 下沉到基础层，消除 `core ↔ net` 反向依赖；
- 新增 `tests/check_globals.py`：字节码级扫 `LOAD_GLOBAL`，专抓「import 时不报错、真正调用才炸」的跨模块缺失。拆分中靠它一次定位 10 处问题。

拆分前后对比：旧文件 202 个顶层符号，**全部保留**（`CHANGELOG` 曾漏掉，被离屏渲染抓到并补回 `core/changelog.py`）。

---

## 四、安装包（只发 Setup.exe）

按「像正常软件一样安装」的要求：

| 项 | 本版 |
|---|---|
| 选择安装目录 | 首次安装显示向导页，可改路径 |
| 覆盖安装 | `DisableDirPage=auto` + `UsePreviousAppDir=yes`，沿用上次目录**不再重复问** |
| 桌面快捷方式 | 可选，且 `UsePreviousTasks=yes` 记住上次选择 |
| 完成页 | 新增可勾选的「立即运行」 |
| 卸载 | 新增可选「同时删除个人数据」，**默认不勾**防误删 |
| 发布物 | 只有 `JDrop_V4.13.3.0_Setup.exe`，`dist\JDrop.exe` 只是打包中间产物 |

一个刻意的取舍：完成页加了勾选框，但**没有**加 `skipifsilent`。静默安装（软件内自动更新）时仍会自动拉起新版 —— 这是 V4.10-beta3 起既定的覆盖更新体验，加 `skipifsilent` 会让更新完用户看不到程序，属于回退。

代码签名按你的决定**不买**，因此下载后仍会有 SmartScreen 提示。

---

## 五、验证

| 用例 | 结果 |
|---|---|
| `tests/smoke_v4132.py`（预检/上传/续传/迁移/暂停/清扫/磁盘口径） | 19/19 |
| `tests/security_v49.py` | 35/35 |
| `tests/routing_v49.py` | 29/29 |
| `tests/qt_arch_check.py`（含死文件断言） | 7/7 |
| `tests/check_globals.py` | 0 处未定义全局名 |
| `py_compile` 全量（src + core + net） | 通过 |
| 离屏渲染四页 `--selftest-ui` | `pages_ok=True` |
| Inno Setup 6.7.4 编译 `build/JDrop_V4.10.iss` | 通过 |
| `build/selfcheck.py 4.13.3.0` | 两 EXE PE 版本 + 冷启动 |

---

## 发布形态

- `JDrop_V4.13.3.0_Setup.exe`（Windows x64）
- `SHA256SUMS.txt`

> macOS 包需在 Mac 构建机上出包后补入本 Release；在此之前 macOS 端检查更新会提示暂无可用安装包，不会误下错误文件。

署名：小囧同学
