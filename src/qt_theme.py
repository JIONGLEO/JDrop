# -*- coding: utf-8 -*-
"""qt_theme —— V4.8.0 统一 QSS 样式系统。

视觉参考：微信 PC / 飞书。原则：极简、成熟、流畅、实用。
- 中性灰底 + 单一强调色（蓝 #007AFF 延续品牌；V5.3 主色归一）；
- 无玻璃、无大面积渐变、无复杂阴影；仅 1px 边框 + 扁平填充；
- 浅色 / 深色两套令牌，所有控件样式由 build_qss 统一生成；
- 高 DPI：所有尺寸以 px 定义，由 Qt 的 devicePixelRatio 自动缩放。
署名：小囧同学
"""
from __future__ import annotations

import os
import sys

# ---------------------------------------------------------------------------
# V4.15 字体系统
# ---------------------------------------------------------------------------
# 评估结论（MiSans）：
# - 小米官方《MiSans 字体知识产权许可协议》允许免费商用与「嵌入式使用」，
#   但要求：① 在软件中特别注明使用了 MiSans；② 不得对字体本身改编/二次开发，
#   且不得单独再分发字体文件。
# - 原样打包 3 个字重会让约 31MB 的安装包体积接近翻倍；而子集化（裁剪字形）
#   存在被认定为「改编」的合规风险。
# 因此本版策略：**优先使用本机已安装的 MiSans**（自动探测，含常见家族名），
# 未安装则回退平台最佳中文 UI 字体（Windows 微软雅黑 UI / macOS 苹方 /
# Linux 思源黑体），并统一字号、字重、行高、字距与渲染偏好，保证两端观感一致。
# 探测与回退见 resolve_families()；关于页对本机命中情况如实说明。

MI_SANS_NAMES = ("MiSans", "MiSans VF", "MiSans Global", "MiSans-Demibold")
UI_CANDIDATES_WIN = MI_SANS_NAMES + ("Microsoft YaHei UI", "Microsoft YaHei",
                                     "Noto Sans SC", "Source Han Sans SC")
UI_CANDIDATES_MAC = MI_SANS_NAMES + ("PingFang SC", "Hiragino Sans GB",
                                     "Noto Sans SC", "Microsoft YaHei UI")
UI_CANDIDATES_LINUX = MI_SANS_NAMES + ("Noto Sans CJK SC", "Source Han Sans SC",
                                       "WenQuanYi Micro Hei", "Droid Sans Fallback")
MONO_CANDIDATES_WIN = ("Cascadia Mono", "Consolas", "Courier New")
MONO_CANDIDATES_MAC = ("SF Mono", "Menlo", "Monaco", "Courier")
MONO_CANDIDATES_LINUX = ("DejaVu Sans Mono", "Noto Sans Mono CJK SC", "Liberation Mono")

# 运行时解析结果（init_fonts 后写入）；初值为各平台最保守默认
FONT_UI = "Microsoft YaHei UI"
FONT_MONO = "Consolas"
FONT_UI_SOURCE = "default"      # 便于「关于」页与排障如实说明来源

# 字号（px；Qt 按 devicePixelRatio 自动缩放）—— V4.15 按可读性重新定标：
# 页面标题 20 / 卡片标题 16 / 正文·按钮 14 / 辅助说明 13 / 角标·caption 12，
# 旧令牌名保留（值上调），全站引用一次性放大，避免逐处改写造成口径分裂。
FONT_XS = 12      # 角标、辅助说明、导轨文字
FONT_SM = 13      # 次要文本、副标题、说明
FONT_BASE = 14    # 正文、按钮、输入框
FONT_MD = 16      # 卡片标题、分组标题
FONT_LG = 20      # 页面主标题
FONT_XL = 22      # 空态大标题
# 语义别名（新页面优先用语义名）
FONT_PAGE = FONT_LG
FONT_SECTION = FONT_MD
FONT_BODY = FONT_BASE
FONT_BTN = FONT_BASE
FONT_AUX = FONT_SM
FONT_CAPTION = FONT_XS
FONT_DOT = 10     # 在线/离线圆点字形
FONT_CL_VER = 17  # 更新日志版本号（介于卡片标题与页面标题之间）
FONT_BADGE = 11   # 数字角标（空间受限处，如导航红点）
# 字重层级（Qt.QFont.Weight）：拒绝「全站加粗」，也拒绝无层级
W_NORMAL, W_MEDIUM, W_SEMI, W_BOLD = 400, 500, 600, 700


def _candidate_families():
    if sys.platform == "darwin":
        return UI_CANDIDATES_MAC, MONO_CANDIDATES_MAC
    if sys.platform.startswith("linux"):
        return UI_CANDIDATES_LINUX, MONO_CANDIDATES_LINUX
    return UI_CANDIDATES_WIN, MONO_CANDIDATES_WIN


def resolve_families():
    """按平台优先级链探测可用字族；无 QApplication 时返回平台默认（不报错）。

    字体探测失败（缺 QFontDatabase / 系统字体异常）→ 安全回退，界面不崩。
    """
    ui_list, mono_list = _candidate_families()
    try:
        from PySide6.QtGui import QFontDatabase
        db = QFontDatabase()
        fams = {f.strip().lower() for f in db.families()}
    except Exception:
        # 探测不可用（无 QApplication / 字体服务异常）：按平台次优先默认返回
        defaults = {"win32": ("Microsoft YaHei UI", "Consolas"),
                    "darwin": ("PingFang SC", "Menlo")}
        return defaults.get(sys.platform, ("Noto Sans CJK SC", "DejaVu Sans Mono"))
    ui = next((f for f in ui_list if f.lower() in fams), "sans-serif")
    mono = next((f for f in mono_list if f.lower() in fams), "monospace")
    return ui, mono


def init_fonts(app=None):
    """应用启动时调用：解析字族 + 设置全局字体与渲染偏好（hinting/字距）。

    返回 (ui_family, mono_family, source) 供「关于」页展示。
    """
    global FONT_UI, FONT_MONO, FONT_UI_SOURCE
    ui, mono = resolve_families()
    FONT_UI, FONT_MONO = ui, mono
    src = ("MiSans（本机已安装，按官方协议署名使用）" if ui in MI_SANS_NAMES
           else ("系统字体回退：" + ui if ui != UI_CANDIDATES_WIN[1] else ui))
    FONT_UI_SOURCE = ui
    if app is not None:
        f = make_font(FONT_BASE)
        app.setFont(f)
    return ui, mono, src


def make_font(px: int, weight: int = W_NORMAL, mono: bool = False) -> "QFont":
    """统一字体工厂：像素字号 + 字重层级 + 中文渲染偏好（禁字面量 QFont）。

    PySide6 的 QFont.setWeight 只接受 QFont.Weight 枚举，传 int 会报
    「called with wrong argument types」，故此处显式映射。
    """
    from PySide6.QtGui import QFont
    f = QFont(FONT_MONO if mono else FONT_UI)
    f.setPixelSize(int(px))
    _wmap = {400: QFont.Weight.Normal, 500: QFont.Weight.Medium,
             600: QFont.Weight.DemiBold, 700: QFont.Weight.Bold}
    f.setWeight(_wmap.get(int(weight), QFont.Weight.Normal))
    # 12~14px 中文在低分屏易发虚：强制整像素 hinting + 抗锯齿，轻微加字距
    f.setHintingPreference(QFont.PreferFullHinting)
    f.setStyleStrategy(QFont.PreferAntialias)
    if not mono:
        f.setLetterSpacing(QFont.AbsoluteSpacing, 0.2)
    return f


def font_info() -> dict:
    return {"ui": FONT_UI, "mono": FONT_MONO, "source": FONT_UI_SOURCE}

# ---------------------------------------------------------------------------
# V4.13.3 尺寸体系
# ---------------------------------------------------------------------------
# 此前字号、间距、圆角全部以裸数字散落在 210 行 QSS 与 20+ 个页面里：
# setSpacing 出现 8 种取值、setContentsMargins 22 处 15 种组合、
# 页面根边距三套(24/18/20/14、28/20/28/16、0)，同一 App 三种节奏。
# 这里定死一套刻度，页面层只许引用常量，不再写字面量。

# 间距（4 的倍数，唯一节奏）
SP_1, SP_2, SP_3, SP_4 = 4, 8, 12, 16
SP_5, SP_6, SP_7 = 20, 24, 32

# V5.3 / U-02 设计系统 v3：8px 网格、紧凑桌面密度
PAGE_PAD_H = 16   # 左右内边距
PAGE_PAD_V = 12   # 上下内边距
PAGE_GAP = 8      # 区块之间
HEADER_H = 36     # 页面标题区高度

# 圆角（4/6/8，取消大圆角网页感）
R_SM, R_MD, R_LG, R_FULL = 4, 6, 8, 999

# 控件高度（避免按钮/输入框/下拉高低不齐）
H_BTN, H_INPUT, H_ROW, H_ITEM = 30, 30, 36, 44

# 语义别名：供给 QSS 与自绘控件共用，改一处全站生效
SPACING_SCALE = (SP_1, SP_2, SP_3, SP_4, SP_5, SP_6, SP_7)


# ---------------------------------------------------------------------------
# 设计令牌
# ---------------------------------------------------------------------------
LIGHT = dict(
    NAME="light",
    # 层级
    BG="#EFF4F6",            # 窗口底
    SIDEBAR="#F9FCFC",       # 导轨 / 会话列表底
    SIDEBAR_ACTIVE="#E6E8EB",# 会话列表悬停
    CHAT_BG="#EDF4F4",       # 聊天区底
    CARD="#FFFFFF",          # 卡片 / 面板
    CARD_ALT="#FAFBFC",      # 表格奇偶行
    INPUT="#FFFFFF",         # 输入框底
    HOVER="#EEF0F3",         # 通用悬停
    PRESS="#E3E6EA",         # 通用按下
    # 文本
    TEXT="#1F2329",
    TEXT_2="#4E5969",   # V4.15：次级文字提亮（原 646A73 在 13px 下发灰）
    TEXT_3="#5A6673",   # V4.15：辅助文字同样保证 4.5:1 以上
    TEXT_DISABLED="#BBBFC4",
    TEXT_ON_PRIMARY="#FFFFFF",
    # 强调（V5.3 / U-01：品牌主色归一回 #007AFF，与 Logo / 手机端 / 常量一致）
    PRIMARY="#007AFF",
    PRIMARY_HOVER="#0062CC",
    PRIMARY_PRESS="#0052AD",
    PRIMARY_SOFT="#E6F1FF",
    BUBBLE_OUT="#D6E9FF",    # 发送气泡（品牌浅蓝）
    BUBBLE_OUT_TEXT="#1F2329",
    BUBBLE_IN="#FFFFFF",
    # 状态
    SUCCESS="#16A34A",
    SUCCESS_SOFT="#E6F6EC",
    WARNING="#D97706",
    WARNING_SOFT="#FFF4E5",
    DANGER="#DC2626",
    DANGER_SOFT="#FDECEC",
    BADGE="#FA5151",
    # 线
    BORDER="#E5E7EB",
    BORDER_STRONG="#D3D6DB",
    DIVIDER="#EDEFF2",
    # 其他
    SCROLLBAR="#C9CDD4",
    SCROLLBAR_HOVER="#A8AEB8",
    SHADOW="rgba(0,0,0,0)",
)

DARK = dict(
    NAME="dark",
    BG="#101B21",
    SIDEBAR="#142229",
    SIDEBAR_ACTIVE="#2A2D32",
    CHAT_BG="#101B21",
    CARD="#192C32",
    CARD_ALT="#2A2D32",
    INPUT="#2A2D32",
    HOVER="#30343A",
    PRESS="#363B42",
    TEXT="#E6E8EB",
    TEXT_2="#B8BFC9",   # V4.15 深色次级文字提亮
    TEXT_3="#98A2AF",
    TEXT_DISABLED="#4F545B",
    TEXT_ON_PRIMARY="#FFFFFF",
    PRIMARY="#0A84FF",
    PRIMARY_HOVER="#409CFF",
    PRIMARY_PRESS="#0062CC",
    PRIMARY_SOFT="#16304D",
    BUBBLE_OUT="#1E3F66",
    BUBBLE_OUT_TEXT="#E6E8EB",
    BUBBLE_IN="#2A2D32",
    SUCCESS="#3CC06E",
    SUCCESS_SOFT="#1E3328",
    WARNING="#F0A04B",
    WARNING_SOFT="#3A2A16",
    DANGER="#EF5B5B",
    DANGER_SOFT="#3A2222",
    BADGE="#EF5B5B",
    BORDER="#34383E",
    BORDER_STRONG="#44494F",
    DIVIDER="#2C3036",
    SCROLLBAR="#4A4F56",
    SCROLLBAR_HOVER="#5F656D",
    SHADOW="rgba(0,0,0,0)",
)


def palette(mode: str) -> dict:
    return DARK if mode == "dark" else LIGHT


def theme_palette(p: dict):
    """V4.9.1：QPalette 与 QSS 令牌同步。

    仅设 QSS 时，滚动区视口等默认 palette 表面仍按系统浅色填充，
    深色下露白块；应用级 palette 同步后全界面层级统一。
    """
    from PySide6.QtGui import QPalette, QColor
    pal = QPalette()
    c = lambda k: QColor(p[k])
    pal.setColor(QPalette.Window, c("BG"))
    pal.setColor(QPalette.WindowText, c("TEXT"))
    pal.setColor(QPalette.Base, c("INPUT"))
    pal.setColor(QPalette.AlternateBase, c("CARD_ALT"))
    pal.setColor(QPalette.Text, c("TEXT"))
    pal.setColor(QPalette.Button, c("CARD"))
    pal.setColor(QPalette.ButtonText, c("TEXT"))
    pal.setColor(QPalette.ToolTipBase, c("CARD"))
    pal.setColor(QPalette.ToolTipText, c("TEXT"))
    pal.setColor(QPalette.PlaceholderText, c("TEXT_3"))
    pal.setColor(QPalette.Highlight, c("PRIMARY"))
    pal.setColor(QPalette.HighlightedText, c("TEXT_ON_PRIMARY"))
    pal.setColor(QPalette.Link, c("PRIMARY"))
    pal.setColor(QPalette.Light, c("CARD"))
    pal.setColor(QPalette.Midlight, c("CARD_ALT"))
    pal.setColor(QPalette.Mid, c("BORDER"))
    pal.setColor(QPalette.Dark, c("BORDER_STRONG"))
    pal.setColor(QPalette.Shadow, QColor(0, 0, 0))
    for role in (QPalette.WindowText, QPalette.Text, QPalette.ButtonText):
        pal.setColor(QPalette.Disabled, role, c("TEXT_DISABLED"))
    pal.setColor(QPalette.Disabled, QPalette.Window, c("BG"))
    pal.setColor(QPalette.Disabled, QPalette.Base, c("CARD_ALT"))
    pal.setColor(QPalette.Disabled, QPalette.Highlight, c("HOVER"))
    pal.setColor(QPalette.Disabled, QPalette.HighlightedText, c("TEXT_DISABLED"))
    return pal


# ---------------------------------------------------------------------------
# QSS 生成
# ---------------------------------------------------------------------------
_ARROW_CACHE: dict = {}


def _arrow_png(color: str) -> str:
    """V4.10-beta3：运行时生成下拉 chevron PNG（border-triangle 在部分
    Qt 版本渲染为灰块，改用真实图标保证一致）。返回临时文件绝对路径。"""
    key = color
    path = _ARROW_CACHE.get(key)
    if path and os.path.exists(path):
        return path
    from PySide6.QtGui import QPixmap, QPainter, QPen, QColor, QPolygonF
    from PySide6.QtCore import Qt, QPointF
    dpr = 2
    size = 12 * dpr
    pm = QPixmap(size, size)
    pm.fill(Qt.transparent)
    q = QPainter(pm)
    q.setRenderHint(QPainter.Antialiasing, True)
    pen = QPen(QColor(color))
    pen.setWidthF(1.7 * dpr)
    pen.setCapStyle(Qt.RoundCap)
    pen.setJoinStyle(Qt.RoundJoin)
    q.setPen(pen)
    q.drawPolyline(QPolygonF([QPointF(3 * dpr, 4.5 * dpr),
                              QPointF(6 * dpr, 7.5 * dpr),
                              QPointF(9 * dpr, 4.5 * dpr)]))
    q.end()
    import tempfile
    fp = os.path.join(tempfile.gettempdir(),
                      f"jdrop_chevron_{abs(hash(color))}.png")
    pm.save(fp, "PNG")
    _ARROW_CACHE[key] = fp
    return fp


_CURRENT_PALETTE: dict = {}


def current_palette() -> dict:
    """返回最近一次 build_qss 使用的调色板，供自绘控件(Combo 等)取主题色。"""
    return _CURRENT_PALETTE or palette("light")


def _build_qss_v1(p: dict) -> str:
    global _CURRENT_PALETTE
    _CURRENT_PALETTE = p
    f = FONT_UI
    _chev = _arrow_png(p["TEXT_2"]).replace("\\", "/")
    _chev_h = _arrow_png(p["PRIMARY"]).replace("\\", "/")
    _dark = p["NAME"] == "dark"
    # 深色主题下 soft 徽标文字提亮（PRIMARY/SUCCESS/WARNING 直接放深色 soft 底上偏闷）
    soft_txt = (p["PRIMARY_SOFT"], "#8FB4FF" if _dark else p["PRIMARY"],
                p["SUCCESS_SOFT"], "#63D08D" if _dark else p["SUCCESS"],
                p["WARNING_SOFT"], "#F5B971" if _dark else p["WARNING"])
    return f"""
/* ===== 基础 ===== */
QWidget {{ font-family: "{f}"; font-size: {FONT_BASE}px; font-weight: {W_NORMAL}; color: {p['TEXT']}; }}
QMainWindow, QWidget#root {{ background: {p['BG']}; }}
QLabel {{ background: transparent; }}
QLabel#h1 {{ font-size: {FONT_LG}px; font-weight: {W_BOLD}; color: {p['TEXT']}; }}
QLabel#h2 {{ font-size: {FONT_MD}px; font-weight: {W_SEMI}; color: {p['TEXT']}; }}
QLabel#muted {{ color: {p['TEXT_2']}; font-size: {FONT_SM}px; }}
QLabel#tiny {{ color: {p['TEXT_3']}; font-size: {FONT_XS}px; }}
QLabel#row_title {{ font-weight: {W_SEMI}; font-size: {FONT_BODY}px; color: {p['TEXT']}; }}
QWidget#pagebg {{ background: {p['BG']}; }}
/* V4.13.3：页面容器统一收归 QSS，不再各页内联写死 */
QFrame#webcard {{ background: {p['CARD']}; border: 1px solid {p['BORDER']}; border-radius: {R_LG}px; }}
QFrame#emptyhint {{ background: transparent; border: 1px dashed {p['BORDER_STRONG']}; border-radius: {R_LG}px; }}
QLabel#emptyhint_text {{ color: {p['TEXT_2']}; font-size: {FONT_AUX}px; background: transparent; border: none; }}
QFrame#sechdr {{ background: transparent; border-bottom: 1px solid {p['BORDER']}; }}
QLabel#sec_title {{ color: {p['TEXT']}; font-size: {FONT_SECTION}px; font-weight: {W_SEMI}; background: transparent; border: none; }}
QLabel#sec_chevron {{ color: {p['TEXT_2']}; font-size: {FONT_BASE}px; background: transparent; border: none; }}
QLabel#sec_badge {{ color: {p['PRIMARY']}; background: {p['PRIMARY_SOFT']}; font-size: {FONT_XS}px; font-weight: 600; border-radius: 9px; padding: 1px 8px; border: none; }}
QLabel#device_name {{ color: {p['TEXT']}; font-size: {FONT_BODY}px; font-weight: {W_SEMI}; }}
QLabel#device_meta {{ color: {p['TEXT_2']}; font-size: {FONT_CAPTION}px; }}
QLabel#qr_surface {{ background: #FFFFFF; border-radius: {R_MD}px; }}

QFrame#dropzone {{ background: {p['PRIMARY_SOFT']}; border: 1px dashed {p['PRIMARY']}; border-radius: {R_LG}px; }}
QFrame#qrcard {{ background: {p['CARD']}; border: 1px solid {p['BORDER']}; border-radius: {R_LG}px; }}
QFrame#mebar {{ background: {p['CARD']}; border: 1px solid {p['BORDER']}; border-radius: {R_MD}px; }}
QFrame#devrow {{ background: {p['CARD']}; border: 1.5px solid {p['BORDER']}; border-radius: {R_MD}px; }}
QFrame#devrow[selected="true"] {{ border-color: {p['PRIMARY']}; }}
QFrame#reqcard {{ background: {p['CARD']}; border: 1px solid {p['PRIMARY']}; border-radius: {R_MD}px; }}
QFrame#reqcard[accent="warn"] {{ border-color: {p['WARNING']}; }}
QLabel#warning {{ color: {p['WARNING']}; }}
/* V4.15 告警条：把散落的黄字提示收进统一容器（浅底 + 圆角 + 图标位） */
QLabel#alert {{ background: {p['WARNING_SOFT']}; color: {p['TEXT_2']};
    border: 1px solid {p['WARNING']}; border-radius: {R_SM}px;
    padding: 8px 10px; font-size: {FONT_AUX}px; }}
QLabel#dev_mark {{ color: {p['TEXT_2']}; }}
QFrame#devrow[selected="true"] QLabel#dev_mark {{ color: {p['PRIMARY']}; }}

QLabel#device_name[offline="true"] {{ color: {p['TEXT_2']}; }}
QLineEdit#msg_date {{ background: {p['INPUT']}; color: {p['TEXT']}; border: 1px solid {p['BORDER_STRONG']}; border-radius: 9px; padding: 6px 12px; min-height: 20px; }}
QLineEdit#msg_date:hover {{ border-color: {p['PRIMARY']}; }}
QLineEdit#msg_date:focus {{ border: 1.5px solid {p['PRIMARY']}; }}
QLabel#primary {{ color: {p['PRIMARY']}; }}
QLabel#danger {{ color: {p['DANGER']}; }}
QLabel#success {{ color: {p['SUCCESS']}; }}
QToolTip {{ background: {p['CARD']}; color: {p['TEXT']}; border: 1px solid {p['BORDER']};
    padding: 6px 10px; border-radius: 6px; }}

/* ===== 左侧导航导轨 ===== */
QFrame#studio {{ background: {p['CARD']}; border: 1px solid {p['DIVIDER']}; border-radius: 16px; }}
QFrame#navrail QToolButton#nav:checked {{ background: {p['PRIMARY_SOFT']}; border: none; }}
QFrame#navrail {{ background: {p['CARD']}; border-bottom: 1px solid {p['DIVIDER']}; }}
QToolButton#nav {{ background: transparent; border: none; border-radius: {R_MD}px;
    color: {p['TEXT_2']}; padding: 8px 2px 6px 2px; font-size: {FONT_XS}px; }}
QToolButton#nav:hover {{ background: {p['HOVER']}; color: {p['TEXT']}; }}
QToolButton#nav:checked {{ background: {p['CARD']}; color: {p['PRIMARY']};
    font-weight: {W_SEMI}; border-left: 3px solid {p['PRIMARY']}; }}
QToolButton#nav_badge {{ background: {p['BADGE']}; color: white; border: none; border-radius: 8px;
    font-size: {FONT_BADGE}px; font-weight: {W_SEMI}; padding: 0 5px; min-width: 16px; }}

/* ===== 卡片 / 面板 ===== */
QFrame#card {{ background: {p['CARD']}; border: 1px solid {p['BORDER']}; border-radius: {R_MD}px; }}
QFrame#sidebar {{ background: {p['SIDEBAR']}; border: none; }}
QFrame#chatbg {{ background: {p['CHAT_BG']}; border: none; }}
QFrame#titlebar {{ background: {p['CARD']}; border-bottom: 1px solid {p['DIVIDER']}; }}
QFrame#composer {{ background: {p['CARD']}; border-top: 1px solid {p['DIVIDER']}; }}
QFrame#divider {{ background: {p['DIVIDER']}; border: none; max-height: 1px; min-height: 1px; }}

/* ===== 按钮 ===== */
QPushButton {{ background: {p['CARD']}; border: 1px solid {p['BORDER_STRONG']}; border-radius: {R_SM}px;
    padding: 6px 14px; color: {p['TEXT']}; font-size: {FONT_BTN}px; font-weight: {W_MEDIUM}; }}
QPushButton:hover {{ background: {p['HOVER']}; }}
QPushButton:pressed {{ background: {p['PRESS']}; }}
QPushButton:disabled {{ color: {p['TEXT_DISABLED']}; background: {p['CARD']};
    border-color: {p['BORDER']}; }}
QPushButton[kind="primary"] {{ background: {p['PRIMARY']}; border: 1px solid {p['PRIMARY']};
    color: {p['TEXT_ON_PRIMARY']}; font-weight: 600; }}
QPushButton[kind="primary"]:hover {{ background: {p['PRIMARY_HOVER']}; border-color: {p['PRIMARY_HOVER']}; }}
QPushButton[kind="primary"]:pressed {{ background: {p['PRIMARY_PRESS']}; border-color: {p['PRIMARY_PRESS']}; }}
QPushButton[kind="primary"]:disabled {{ background: {p['TEXT_DISABLED']}; border-color: {p['TEXT_DISABLED']}; }}
QPushButton[kind="soft"] {{ background: {p['PRIMARY_SOFT']}; border: 1px solid transparent;
    color: {p['PRIMARY']}; }}
QPushButton[kind="soft"]:hover {{ background: {p['PRIMARY']}; color: {p['TEXT_ON_PRIMARY']}; }}
QPushButton[kind="ghost"] {{ background: transparent; border: 1px solid transparent; color: {p['TEXT_2']}; }}
QPushButton[kind="ghost"]:hover {{ background: {p['HOVER']}; color: {p['TEXT']}; }}
QPushButton[kind="ghost"]:pressed {{ background: {p['PRESS']}; }}
QPushButton[kind="danger"] {{ background: {p['DANGER']}; border: 1px solid {p['DANGER']};
    color: white; }}
QPushButton[kind="danger"]:hover {{ background: {p['DANGER']}; opacity: .9; }}
QPushButton[kind="danger_soft"] {{ background: {p['DANGER_SOFT']}; border: 1px solid transparent; color: {p['DANGER']}; }}
QPushButton[kind="tab"] {{ background: transparent; border: none; border-radius: 16px;
    padding: 6px 16px; color: {p['TEXT_2']}; }}
QPushButton[kind="tab"]:hover {{ background: {p['HOVER']}; }}
QPushButton[kind="tab"]:checked {{ background: {p['PRIMARY_SOFT']}; color: {p['PRIMARY']}; font-weight: 600; }}
QPushButton[kind="chip"] {{ background: transparent; border: 1px solid {p['BORDER_STRONG']};
    border-radius: 15px; padding: 5px 14px; color: {p['TEXT_2']}; font-weight: 500; }}
QPushButton[kind="chip"]:hover {{ background: {p['HOVER']}; color: {p['TEXT']}; }}
QPushButton[kind="chip"]:checked {{ background: {p['PRIMARY']}; border-color: {p['PRIMARY']};
    color: {p['TEXT_ON_PRIMARY']}; font-weight: 600; }}
QPushButton#icon_btn {{ background: transparent; border: none; border-radius: 8px; padding: 4px; }}
QPushButton#icon_btn:hover {{ background: {p['HOVER']}; }}
QPushButton#icon_btn:pressed {{ background: {p['PRESS']}; }}
QPushButton#icon_btn:disabled {{ background: transparent; }}
QToolButton#icon_btn {{ background: transparent; border: 1px solid transparent; border-radius: 8px; padding: 4px; }}
QToolButton#icon_btn:hover {{ background: {p['HOVER']}; }}
QToolButton#icon_btn:pressed {{ background: {p['PRESS']}; }}
QToolButton#icon_btn:checked {{ background: {p['PRIMARY_SOFT']}; border-color: {p['PRIMARY']}; }}
QToolButton#emoji_cell {{ background: transparent; border: none; font-size: 20px; border-radius: 6px; }}
QToolButton#emoji_cell:hover {{ background: {p['HOVER']}; }}
QFrame#composer QToolButton#icon_btn {{ background: transparent; }}
QFrame#composer QToolButton#icon_btn:hover {{ background: {p['HOVER']}; }}

/* ===== 输入框 ===== */
QLineEdit {{ background: {p['INPUT']}; border: 1px solid {p['BORDER']}; border-radius: 6px;
    padding: 6px 10px; color: {p['TEXT']}; selection-background-color: {p['PRIMARY']}; }}
QLineEdit:hover {{ border-color: {p['BORDER_STRONG']}; }}
QLineEdit:focus {{ border-color: {p['PRIMARY']}; }}
QLineEdit:disabled {{ color: {p['TEXT_DISABLED']}; background: {p['CARD_ALT']}; }}
QLineEdit#search {{ background: {p['SIDEBAR_ACTIVE'] if p['NAME']=='light' else p['INPUT']};
    border: 1px solid transparent; border-radius: 16px; padding: 6px 32px 6px 32px; color: {p['TEXT']}; }}
QLineEdit#search:focus {{ background: {p['CARD']}; border-color: {p['PRIMARY']}; }}
QTextEdit {{ background: {p['INPUT']}; border: 1px solid {p['BORDER']}; border-radius: 8px;
    padding: 8px; color: {p['TEXT']}; selection-background-color: {p['PRIMARY']}; }}
QTextEdit:focus {{ border-color: {p['PRIMARY']}; }}
QTextEdit#composer_edit {{ background: {p['CARD']}; border: none; padding: 4px 8px; }}
QTextBrowser {{ background: {p['CARD']}; border: 1px solid {p['BORDER']}; border-radius: 8px; }}
QSpinBox, QDoubleSpinBox {{ background: {p['INPUT']}; border: 1px solid {p['BORDER']};
    border-radius: 6px; padding: 5px 8px; }}
QSpinBox:focus, QDoubleSpinBox:focus {{ border-color: {p['PRIMARY']}; }}
QSpinBox::up-button, QDoubleSpinBox::up-button,
QSpinBox::down-button, QDoubleSpinBox::down-button {{ width: 0; border: none; }}
/* ===== 下拉框（V4.10.2 彻底修复文字被箭头遮挡） ===== */
/* 关键：padding-right 必须 >= drop-down width，否则下拉箭头区会侵入文字区。
   v4.10.1 误设 padding-right:10 < drop-down:30，箭头往左多占 20px → 压字。
   现 padding-right:38 > drop-down:32，文字止于 width-38，分隔线在 width-32，
   留 6px 间隙，箭头(12px+margin)居中于 32px 区内，任何长度文字都不压线。 */
QComboBox {{
    background: {p['INPUT']}; color: {p['TEXT']};
    border: 1px solid {p['BORDER_STRONG']}; border-radius: 9px;
    padding: 6px 38px 6px 12px; min-height: 20px;
    selection-background-color: {p['PRIMARY_SOFT']}; selection-color: {p['PRIMARY']};
}}
QComboBox:hover {{ border: 1px solid {p['PRIMARY']}; background: {p['CARD']}; }}
QComboBox:focus, QComboBox:on {{ border: 1.5px solid {p['PRIMARY']}; }}
QComboBox::drop-down {{
    subcontrol-origin: padding; subcontrol-position: center right;
    width: 34px; border: none; border-left: 1px solid {p['BORDER']};
    background: {p['INPUT']} url("{_chev}") no-repeat center center;
}}
QComboBox:hover::drop-down {{ border-left: 1px solid {p['PRIMARY']}; background: {p['CARD']} url("{_chev_h}") no-repeat center center; }}
QComboBox:focus::drop-down, QComboBox:on::drop-down {{ background: {p['CARD']} url("{_chev_h}") no-repeat center center; }}
QComboBox::down-arrow {{ image: none; width: 0; height: 0; }}
QComboBox:disabled {{ color: {p['TEXT_DISABLED']}; border-color: {p['BORDER']}; }}
QComboBox QAbstractItemView {{
    background: {p['CARD']}; color: {p['TEXT']};
    border: 1px solid {p['BORDER_STRONG']}; border-radius: 10px;
    padding: 5px; outline: none;
    selection-background-color: {p['PRIMARY_SOFT']}; selection-color: {p['PRIMARY']};
}}
QComboBox QAbstractItemView::item {{
    min-height: 26px; padding: 4px 10px; border-radius: 7px; border: none;
}}
QComboBox QAbstractItemView::item:hover {{ background: {p['HOVER']}; }}
QComboBox QAbstractItemView::item:selected {{ background: {p['PRIMARY_SOFT']}; color: {p['PRIMARY']}; }}

/* ===== 复选 / 单选 ===== */
QCheckBox, QRadioButton {{ spacing: 8px; color: {p['TEXT']}; }}
QCheckBox::indicator, QRadioButton::indicator {{ width: 16px; height: 16px; }}
QCheckBox::indicator {{ border: 1.5px solid {p['BORDER_STRONG']}; border-radius: 4px; background: {p['CARD']}; }}
QCheckBox::indicator:hover {{ border-color: {p['PRIMARY']}; }}
QCheckBox::indicator:checked {{ background: {p['PRIMARY']}; border-color: {p['PRIMARY']}; }}
QCheckBox::indicator:disabled {{ border-color: {p['BORDER']}; background: {p['CARD_ALT']}; }}
QRadioButton::indicator {{ border: 1.5px solid {p['BORDER_STRONG']}; border-radius: 8px; background: {p['CARD']}; }}
QRadioButton::indicator:hover {{ border-color: {p['PRIMARY']}; }}
QRadioButton::indicator:checked {{ border: 4.5px solid {p['PRIMARY']}; background: {p['CARD']}; }}

/* ===== 列表 ===== */
QListView {{ background: transparent; border: none; outline: none; }}
QListView::item {{ border: none; }}
QListView::item:selected {{ background: transparent; }}
QTableView {{ background: {p['CARD']}; border: 1px solid {p['BORDER']}; border-radius: 10px;
    gridline-color: {p['DIVIDER']}; selection-background-color: {p['PRIMARY_SOFT']};
    selection-color: {p['PRIMARY']}; outline: none; }}
QTableView::item {{ padding: 6px 10px; border: none; }}
QHeaderView::section {{ background: {p['CARD']}; color: {p['TEXT_3']}; border: none;
    border-bottom: 1px solid {p['DIVIDER']}; padding: 8px 10px; font-weight: 600; }}
QTableCornerButton::section {{ background: {p['CARD']}; border: none; }}

/* ===== 滚动条 ===== */
QScrollBar:vertical {{ background: transparent; width: 8px; margin: 2px; }}
QScrollBar::handle:vertical {{ background: {p['SCROLLBAR']}; border-radius: 4px; min-height: 32px; }}
QScrollBar::handle:vertical:hover {{ background: {p['SCROLLBAR_HOVER']}; }}
QScrollBar::add-line, QScrollBar::sub-line {{ height: 0; width: 0; }}
QScrollBar::add-page, QScrollBar::sub-page {{ background: transparent; }}
QScrollBar:horizontal {{ background: transparent; height: 8px; margin: 2px; }}
QScrollBar::handle:horizontal {{ background: {p['SCROLLBAR']}; border-radius: 4px; min-width: 32px; }}
QScrollBar::handle:horizontal:hover {{ background: {p['SCROLLBAR_HOVER']}; }}
QScrollArea {{ background: transparent; border: none; }}
/* V4.9.1：viewport 默认白palette会在深色下露白块，强制透明继承父底 */
QScrollArea > QWidget {{ background: transparent; }}

/* ===== 进度条 ===== */
QProgressBar {{ background: {p['HOVER']}; border: none; border-radius: 3px; height: 6px; }}
QProgressBar::chunk {{ background: {p['PRIMARY']}; border-radius: 3px; }}

/* ===== 菜单 ===== */
QMenu {{ background: {p['CARD']}; border: 1px solid {p['BORDER']}; border-radius: 8px;
    padding: 6px; }}
QMenu::item {{ padding: 7px 28px 7px 14px; border-radius: 5px; color: {p['TEXT']}; }}
QMenu::item:selected {{ background: {p['HOVER']}; }}
QMenu::item:disabled {{ color: {p['TEXT_DISABLED']}; }}
QMenu::separator {{ height: 1px; background: {p['DIVIDER']}; margin: 4px 8px; }}

/* ===== 对话框 ===== */
QDialog {{ background: {p['BG']}; }}
QMessageBox {{ background: {p['CARD']}; }}
QDialogButtonBox QPushButton {{ min-width: 72px; }}

/* ===== 托盘 / 提示 ===== */
QLabel#toast {{ background: {p['TEXT']}; color: {p['BG']}; border-radius: 8px;
    padding: 9px 18px; font-size: {FONT_AUX}px; font-weight: {W_MEDIUM}; }}
QLabel#badge {{ background: {p['BADGE']}; color: white; border-radius: 8px; font-size: {FONT_BADGE}px;
    font-weight: {W_SEMI}; padding: 0 5px; min-width: 16px; }}
QLabel#badge_soft {{ background: {p['PRIMARY_SOFT']}; color: {p['PRIMARY']}; border-radius: 8px;
    font-size: {FONT_BADGE}px; font-weight: {W_SEMI}; padding: 0 6px; }}
QLabel#online_dot {{ color: {p['SUCCESS']}; font-size: {FONT_DOT}px; }}
QLabel#offline_dot {{ color: {p['TEXT_3']}; font-size: {FONT_DOT}px; }}
QLabel#pill_ok {{ background: {p['SUCCESS_SOFT']}; color: {p['SUCCESS']}; border-radius: 4px;
    padding: 1px 7px; font-size: 11px; }}
QLabel#pill_warn {{ background: {p['WARNING_SOFT']}; color: {p['WARNING']}; border-radius: 4px;
    padding: 1px 7px; font-size: 11px; }}
QLabel#pill_err {{ background: {p['DANGER_SOFT']}; color: {p['DANGER']}; border-radius: 4px;
    padding: 1px 7px; font-size: 11px; }}
QLabel#pill_info {{ background: {p['PRIMARY_SOFT']}; color: {p['PRIMARY']}; border-radius: 4px;
    padding: 1px 7px; font-size: 11px; }}
QLabel#pill_muted {{ background: {p['HOVER']}; color: {p['TEXT_2']}; border-radius: 4px;
    padding: 1px 7px; font-size: 11px; }}

/* ===== V4.15 诊断状态卡片 ===== */
QFrame#diagcard {{ background: {p['CARD']}; border: 1px solid {p['BORDER']};
    border-radius: {R_MD}px; }}
QLabel#diag_dot_err {{ color: {p['DANGER']}; font-size: {FONT_AUX}px; }}\nQLabel#diag_dot_ok {{ color: {p['SUCCESS']}; font-size: {FONT_AUX}px; }}\nQLabel#diag_dot_warn {{ color: {p['WARNING']}; font-size: {FONT_AUX}px; }}

/* ===== V4.14 信息徽标 chip / 统计胶囊 / 设备卡片 ===== */
QLabel#chip_muted {{ background: {p['HOVER']}; color: {p['TEXT_2']}; border-radius: 4px;
    padding: 1px 7px; font-size: {FONT_XS}px; }}
QLabel#chip_info {{ background: {soft_txt[0]}; color: {soft_txt[1]}; border-radius: 4px;
    padding: 1px 7px; font-size: {FONT_XS}px; font-weight: 600; }}
QLabel#chip_ok {{ background: {soft_txt[2]}; color: {soft_txt[3]}; border-radius: 4px;
    padding: 1px 7px; font-size: {FONT_XS}px; font-weight: 600; }}
QLabel#chip_warn {{ background: {soft_txt[4]}; color: {soft_txt[5]}; border-radius: 4px;
    padding: 1px 7px; font-size: {FONT_XS}px; font-weight: 600; }}
QLabel#chip_danger {{ background: {p['DANGER_SOFT']}; color: {p['DANGER']}; border-radius: 4px;
    padding: 1px 7px; font-size: {FONT_XS}px; font-weight: 600; }}
QFrame#statchip {{ background: {p['CARD']}; border: 1px solid {p['BORDER']};
    border-radius: 14px; }}
QFrame#statchip:hover {{ border-color: {p['PRIMARY']}; background: {p['PRIMARY_SOFT']}; }}
QLabel#statchip_text {{ color: {p['TEXT_2']}; font-size: {FONT_SM}px; background: transparent;
    border: none; }}
QLabel#statchip_num {{ color: {p['TEXT']}; font-size: {FONT_SM}px; font-weight: 700;
    background: transparent; border: none; }}
QLabel#statchip_dot_info {{ color: {p['PRIMARY']}; font-size: {FONT_DOT}px; background: transparent; border: none; }}
QLabel#statchip_dot_ok {{ color: {p['SUCCESS']}; font-size: {FONT_DOT}px; background: transparent; border: none; }}
QLabel#statchip_dot_warn {{ color: {p['WARNING']}; font-size: {FONT_DOT}px; background: transparent; border: none; }}
QLabel#statchip_dot_muted {{ color: {p['TEXT_3']}; font-size: {FONT_DOT}px; background: transparent; border: none; }}
QFrame#devcard {{ background: {p['CARD']}; border: 1px solid {p['BORDER']};
    border-radius: {R_LG}px; }}
QFrame#devcard:hover {{ border-color: {p['PRIMARY']}; }}
QFrame#devcard_off {{ background: {p['CARD_ALT']}; border: 1px dashed {p['BORDER_STRONG']};
    border-radius: {R_LG}px; min-height: 122px; }}
QLabel#dev_title {{ color: {p['TEXT']}; font-size: {FONT_BODY}px; font-weight: {W_SEMI}; }}
QLabel#dev_title[offline="true"] {{ color: {p['TEXT_2']}; }}
QLabel#dev_meta {{ color: {p['TEXT_2']}; font-size: {FONT_CAPTION}px; }}
QLabel#dev_ip {{ color: {p['TEXT_2']}; font-size: {FONT_CAPTION}px;
    font-family: "{FONT_MONO}"; letter-spacing: 0.3px; }}
/* V5.0.2 设备页扁平列表行（区别于首页选中行与旧卡片） */
QFrame#devlistrow {{ background: {p['CARD']}; border: none; border-left: 3px solid {p['BORDER']};
    border-radius: 10px; }}
QFrame#devlistrow[online="true"] {{ border-left: 3px solid {p['SUCCESS']}; }}
QFrame#devlistrow:hover {{ background: {p['HOVER']}; }}
QLabel#dev_online {{ color: {p['SUCCESS']}; font-size: {FONT_CAPTION}px; font-weight: {W_SEMI}; }}
QLabel#dev_offline {{ color: {p['TEXT_3']}; font-size: {FONT_CAPTION}px; }}

/* ===== V4.14 更新日志（版本档案卡片） ===== */
QLabel#cl_dot {{ background: {'#6A7078' if _dark else p['TEXT_DISABLED']}; border-radius: 6px; }}
QLabel#cl_dot_cur {{ background: {p['PRIMARY']}; border-radius: 6px; }}
QFrame#cl_line {{ background: {'#3A3F46' if _dark else p['DIVIDER']}; border: none; }}
QFrame#cl_card {{ background: {p['CARD']}; border: 1px solid {p['BORDER']};
    border-radius: {R_MD}px; }}
QFrame#cl_card[cur="true"] {{ border: 1.5px solid {p['PRIMARY']}; }}
QLabel#cl_ver {{ font-size: {FONT_CL_VER}px; font-weight: 700; color: {p['TEXT']}; }}
QLabel#cl_date {{ font-size: {FONT_XS}px; color: {'#9AA1AA' if _dark else p['TEXT_3']}; }}
QLabel#cl_cur {{ background: {p['PRIMARY_SOFT']}; color: {soft_txt[1]}; font-size: {FONT_XS}px;
    font-weight: 700; border-radius: 4px; padding: 2px 8px; }}
QLabel#cl_item {{ color: {p['TEXT']}; font-size: {FONT_BASE}px; }}
QLabel#cl_tag_add {{ background: {soft_txt[2]}; color: {soft_txt[3]}; border-radius: 4px;
    padding: 1px 6px; font-size: {FONT_XS}px; font-weight: 600; }}
QLabel#cl_tag_opt {{ background: {soft_txt[0]}; color: {soft_txt[1]}; border-radius: 4px;
    padding: 1px 6px; font-size: {FONT_XS}px; font-weight: 600; }}
QLabel#cl_tag_fix {{ background: {p['WARNING_SOFT']}; color: {soft_txt[5]}; border-radius: 4px;
    padding: 1px 6px; font-size: {FONT_XS}px; font-weight: 600; }}
QLabel#cl_tag_other {{ background: {p['HOVER']}; color: {p['TEXT_2']}; border-radius: 4px;
    padding: 1px 6px; font-size: {FONT_XS}px; }}
QPushButton#cl_fold {{ background: transparent; border: none; color: {soft_txt[1]};
    font-size: {FONT_SM}px; padding: 2px 4px; text-align: left; }}
QPushButton#cl_fold:hover {{ color: {p['PRIMARY']}; background: {p['PRIMARY_SOFT']};
    border-radius: 6px; }}
QLabel#cl_count {{ color: {'#9AA1AA' if _dark else p['TEXT_3']}; font-size: {FONT_XS}px; }}
"""


# ---------------------------------------------------------------------------
# QSS 辅助：运行期按调色板给单个控件设样式（Delegate / 自绘用）
# ---------------------------------------------------------------------------
def status_pill(status: str, p: dict) -> str:
    """返回 (objectName, 文本颜色) 给状态标签用。"""
    s = status or ""
    if s in ("已完成", "done"):
        return "pill_ok"
    if s in ("失败", "已拒绝", "error", "failed"):
        return "pill_err"
    if s in ("已暂停", "等待重连", "等待同意", "等待确认", "paused", "pending"):
        return "pill_warn"
    if s in ("已取消", "cancelled", "取消"):
        return "pill_muted"
    if s in ("传输中", "发送中", "校验中", "排队", "待发送", "receiving", "sending"):
        return "pill_info"
    return "pill_muted"


def build_qss(p: dict) -> str:
    """V5.3 / U-02：默认返回设计系统 v3 的桌面化 QSS。"""
    try:
        from qt_theme_v3 import build_qss_v3
        return build_qss_v3(p)
    except Exception:
        return _build_qss_v1(p)
