# -*- coding: utf-8 -*-
"""V5.3 / U-02 设计系统 v3：桌面化密度、发丝分隔线、表格/命令栏/状态栏规格。

在 qt_theme.build_qss 的基础上叠加 v3 覆盖规则，保证既有选择器不失效，
同时让所有页面（不逐页改业务方法）都获得统一的原生桌面软件观感。
"""

from __future__ import annotations

import qt_theme


def build_qss_v3(p: dict) -> str:
    base = qt_theme._build_qss_v1(p) if hasattr(qt_theme, "_build_qss_v1") else ""
    acc = p["PRIMARY"]
    soft = p["PRIMARY_SOFT"]
    border = p["BORDER"]
    div = p["DIVIDER"]
    card = p["CARD"]
    bg = p["BG"]
    txt = p["TEXT"]
    txt2 = p["TEXT_2"]
    hover = p["HOVER"]

    # 保存原 v1 生成器供回退
    if not hasattr(qt_theme, "_build_qss_v1"):
        qt_theme._build_qss_v1 = qt_theme.build_qss
        base = qt_theme._build_qss_v1(p)

    v3 = f"""
/* ===== V5.3 设计系统 v3：原生软件密度 ===== */
QWidget {{ font-size: {qt_theme.FONT_BASE}px; }}
QFrame#webcard, QFrame#qrcard, QFrame#mebar, QFrame#devrow {{
    border-radius: {qt_theme.R_LG}px; border: 1px solid {border}; }}
QFrame#dropzone {{
    background: {bg}; border: 1px solid {border}; border-radius: {qt_theme.R_LG}px; }}
QFrame#emptyhint {{ border-radius: {qt_theme.R_LG}px; }}
QLabel#h1 {{ font-size: {qt_theme.FONT_LG}px; }}
QLabel#sec_title {{ font-size: {qt_theme.FONT_BASE}px; }}
QPushButton, QToolButton {{ min-height: {qt_theme.H_BTN}px; }}
QLineEdit, QComboBox, QSpinBox, QDoubleSpinBox {{
    box-sizing: border-box; min-height: {qt_theme.H_INPUT}px;
    padding-top: 1px; padding-bottom: 1px; }}
QLineEdit#search {{ box-sizing: border-box; min-height: {qt_theme.H_INPUT}px;
    padding-top: 1px; padding-bottom: 1px; padding-left: 32px; }}
QHeaderView::section {{
    background: {card}; color: {txt2}; border: none;
    border-bottom: 1px solid {border}; padding: 6px 8px; font-size: {qt_theme.FONT_XS}px;
    font-weight: 600; }}
QTableView, QTableWidget, QTreeView, QListView {{
    background: {card}; alternate-background-color: {p['CARD_ALT']};
    border: 1px solid {border}; border-radius: {qt_theme.R_SM}px;
    gridline-color: {div}; selection-background-color: {soft};
    selection-color: {txt}; outline: 0; }}
QTableWidget::item, QTableView::item {{ padding: 4px 8px; border-bottom: 1px solid {div}; }}
QTableWidget::item:selected, QTableView::item:selected {{ background: {soft}; color: {txt}; }}

/* ===== 六层桌面窗口外壳 ===== */
QFrame#cmdbar {{
    background: {card}; border-bottom: 1px solid {border}; }}
QFrame#cmdbar QLabel#cmd_title {{
    font-size: {qt_theme.FONT_BASE}px; font-weight: 600; color: {txt}; }}
QLineEdit#cmd_search {{
    background: {p['INPUT']}; border: 1px solid {border}; border-radius: {qt_theme.R_SM}px;
    padding: 0 10px; min-height: {qt_theme.H_BTN}px; }}
QToolButton#cmd_more {{
    background: {p['INPUT']}; border: 1px solid {border}; border-radius: {qt_theme.R_SM}px;
    padding: 0 10px; min-height: {qt_theme.H_BTN}px; color: {txt}; }}
QToolButton#cmd_more:hover {{ background: {p['HOVER']}; border-color: {p['PRIMARY']}; }}
QFrame#navpane {{
    background: {p['SIDEBAR']}; border-right: 1px solid {border}; }}
QFrame#navpane QLabel#nav_group {{
    font-size: {qt_theme.FONT_XS}px; color: {txt2}; padding: 8px 12px 4px;
    font-weight: 600; }}
QFrame#statusbar {{
    background: {card}; border-top: 1px solid {border}; }}
QFrame#statusbar QLabel {{
    font-size: {qt_theme.FONT_XS}px; color: {txt2}; background: transparent; }}
QFrame#detailpane {{
    background: {card}; border-left: 1px solid {border}; }}
QFrame#v3toolbar {{
    background: {card}; border: 1px solid {border}; border-radius: {qt_theme.R_MD}px; }}
QFrame#v3row {{
    background: {card}; border-bottom: 1px solid {div}; }}
QFrame#v3row:hover {{ background: {hover}; }}
QFrame#v3row[selected="true"] {{ background: {soft}; }}
QLabel#v3colhead {{
    color: {txt2}; font-size: {qt_theme.FONT_XS}px; font-weight: 600;
    background: {p['CARD_ALT']}; padding: 6px 8px; border-bottom: 1px solid {border}; }}
QLabel#v3status_ok {{ color: {p['SUCCESS']}; font-size: {qt_theme.FONT_XS}px; }}
QLabel#v3status_warn {{ color: {p['WARNING']}; font-size: {qt_theme.FONT_XS}px; }}
QLabel#v3status_err {{ color: {p['DANGER']}; font-size: {qt_theme.FONT_XS}px; }}
QFrame#v3applybar {{
    background: {soft}; border: 1px solid {acc}; border-radius: {qt_theme.R_MD}px; }}
QFrame#v3devrow {{
    background: {card}; border: 1px solid {border}; border-radius: {qt_theme.R_SM}px; }}
QFrame#v3devrow[online="true"] {{ border-left: 3px solid {p['SUCCESS']}; }}
QFrame#v3devrow:hover {{ background: {hover}; }}
QDialog#commandPalette {{ background: {card}; border: 1px solid {border}; }}
QListWidget#cmdList {{ background: {card}; border: 1px solid {border};
    border-radius: {qt_theme.R_SM}px; }}
"""
    return base + v3
