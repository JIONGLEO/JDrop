# -*- coding: utf-8 -*-
"""qt_mobile_dialog —— V4.8.3 手机互传二维码弹窗。

- 二维码内容：http://<本机IP>:<端口>/m/#c=<接入码>（5 分钟有效、单次兑换）
- 显示接入地址 / 接入码 / 有效期倒计时 / 刷新
- 已接入网页设备列表：推送文件 / 断开
- 明示 HTTP 明文传输边界（不虚假宣称加密）
署名：小囧同学
"""
from __future__ import annotations

import io
import time

from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QIcon, QPixmap
from PySide6.QtWidgets import (QDialog, QVBoxLayout, QHBoxLayout, QLabel, QFrame,
                               QScrollArea, QWidget, QFileDialog)

from qt_theme import palette
from qt_widgets import button, app_logo_pixmap
from qt_dialogs import confirm
import lan_core as core


def qr_pixmap(text: str, px: int = 220) -> QPixmap:
    """segno 生成 QR（纯 Python，零第三方运行时依赖链）。失败返回空图。"""
    pm = QPixmap()
    try:
        import segno
        q = segno.make(text, error="m")
        buf = io.BytesIO()
        q.save(buf, kind="png", scale=8, border=2)
        pm.loadFromData(buf.getvalue())
        if not pm.isNull() and (pm.width() != px or pm.height() != px):
            pm = pm.scaled(px, px, Qt.KeepAspectRatio, Qt.SmoothTransformation)
    except Exception:
        pass
    return pm


class MobileDialog(QDialog):
    def __init__(self, win):
        super().__init__(win)
        self.win = win
        self.be = win.be
        self.setObjectName("mobileDlg")
        self.setWindowTitle("手机互传 · JDrop")
        self.resize(560, 700)
        self.setMinimumSize(480, 560)
        self.setWindowIcon(QIcon(app_logo_pixmap(64, self.devicePixelRatioF())))
        self._theme = "light"
        self._expires = 0.0

        lay = QVBoxLayout(self)
        lay.setContentsMargins(22, 18, 22, 16)
        lay.setSpacing(10)
        t = QLabel("手机互传")
        t.setObjectName("h1")
        lay.addWidget(t)
        self.sub = QLabel("手机相机扫码即开网页，零安装；iPhone / Android 通用，可添加到主屏幕。")
        self.sub.setObjectName("muted")
        self.sub.setWordWrap(True)
        lay.addWidget(self.sub)

        # 二维码卡片
        self.qr_card = QFrame()
        self.qr_card.setObjectName("card")
        ql = QVBoxLayout(self.qr_card)
        ql.setContentsMargins(16, 16, 16, 14)
        ql.setSpacing(8)
        self.qr_label = QLabel()
        self.qr_label.setAlignment(Qt.AlignCenter)
        self.qr_label.setFixedHeight(230)
        ql.addWidget(self.qr_label)
        self.url_label = QLabel()
        self.url_label.setAlignment(Qt.AlignCenter)
        self.url_label.setTextInteractionFlags(Qt.TextSelectableByMouse)
        self.url_label.setWordWrap(True)
        ql.addWidget(self.url_label)
        self.code_label = QLabel()
        self.code_label.setAlignment(Qt.AlignCenter)
        self.code_label.setTextInteractionFlags(Qt.TextSelectableByMouse)
        ql.addWidget(self.code_label)
        row = QHBoxLayout()
        self.ttl_label = QLabel()
        self.ttl_label.setObjectName("muted")
        row.addWidget(self.ttl_label)
        row.addStretch(1)
        self.refresh_btn = button("刷新二维码", "primary", fixed_width=110)
        self.refresh_btn.clicked.connect(self.new_code)
        row.addWidget(self.refresh_btn)
        ql.addLayout(row)
        lay.addWidget(self.qr_card)

        self.notice = QLabel("🔒 数据仅局域网直传，不经云端。⚠️ HTTP 明文传输：接入码是访问授权，"
                             "不是加密；请在可信 WiFi 下使用。")
        self.notice.setObjectName("muted")
        self.notice.setWordWrap(True)
        lay.addWidget(self.notice)

        # 已接入设备
        h = QLabel("已接入的网页设备")
        h.setObjectName("h2")
        lay.addWidget(h)
        self.sess_area = QScrollArea()
        self.sess_area.viewport().setAutoFillBackground(False)  # V4.9.1 深色防白块
        self.sess_area.setWidgetResizable(True)
        self.sess_area.setFrameShape(QFrame.NoFrame)
        self.sess_host = QWidget()
        self.sess_lay = QVBoxLayout(self.sess_host)
        self.sess_lay.setContentsMargins(0, 0, 0, 0)
        self.sess_lay.setSpacing(6)
        self.sess_lay.addStretch(1)
        self.sess_area.setWidget(self.sess_host)
        self.sess_host.setAutoFillBackground(False)  # V4.9.2 深色防白块
        lay.addWidget(self.sess_area, 1)

        self._timer = QTimer(self)
        self._timer.setInterval(1000)
        self._timer.timeout.connect(self._tick)
        self._timer.start()

    # ------------------------------------------------------------------
    def set_theme(self, theme: str):
        self._theme = theme
        p = palette(theme)
        self.setStyleSheet(
            f"QDialog#mobileDlg {{ background: {p['BG']}; }} "
            f"QFrame#card {{ background: {p['CARD']}; border: 1px solid {p['BORDER']}; "
            f"border-radius: 12px; }} "
            f"QFrame#sessrow {{ background: {p['CARD']}; border: 1px solid {p['BORDER']}; "
            f"border-radius: 10px; }}")
        self.refresh_sessions()

    def refresh_all(self):
        st = self.be.mobile.pair_status()
        if not st["active"]:
            self.new_code()
        else:
            self._expires = st["expires"]
            self._render_code()
        self.refresh_sessions()

    def new_code(self):
        info = self.be.mobile.new_pair_code()
        self._expires = info["expires"]
        self._render_code()

    def _url(self) -> str:
        ip = core.get_default_ip() or "127.0.0.1"
        port = self.be.http_port or core.HTTP_BASE_PORT
        code = self.be.mobile.pair_code
        return f"http://{ip}:{port}/m/#c={code}"

    def _render_code(self):
        url = self._url()
        pm = qr_pixmap(url, 220)
        if pm.isNull():
            self.qr_label.setText("二维码生成失败（缺少 segno 库）\n请手动在手机浏览器输入下方地址")
        else:
            self.qr_label.setPixmap(pm)
        base = url.split("#")[0]
        self.url_label.setText(f"手动访问：{base}")
        self.code_label.setText(f"接入码：{self.be.mobile.pair_code}")
        self._tick()

    def _tick(self):
        left = int(self._expires - time.time())
        if left > 0:
            self.ttl_label.setText(f"有效期 {left // 60}:{left % 60:02d} · 单次使用 · 仅限局域网")
        else:
            self.ttl_label.setText("接入码已过期或已使用，点击刷新")

    # ------------------------------------------------------------------
    def refresh_sessions(self):
        p = palette(self._theme)
        while self.sess_lay.count():
            item = self.sess_lay.takeAt(0)
            w = item.widget()
            if w:
                w.deleteLater()
        sessions = self.be.mobile.snapshot()
        if not sessions:
            lb = QLabel("暂无设备接入。扫码后这里会显示手机，可向其推送文件。")
            lb.setObjectName("muted")
            lb.setWordWrap(True)
            self.sess_lay.addWidget(lb)
        for s in sessions:
            row = QFrame()
            row.setObjectName("sessrow")
            rl = QHBoxLayout(row)
            rl.setContentsMargins(12, 8, 12, 8)
            rl.setSpacing(8)
            info = QVBoxLayout()
            nm = QLabel(f"{'🟢' if s['online'] else '🔴'} {s['name']}  ·  "
                        f"{'在线' if s['online'] else '离线'}"
                        + ("  ·  传输中" if s["transferring"] else ""))
            nm.setStyleSheet(f"color: {p['TEXT']}; font-size: 13px; font-weight: 600;")
            meta = QLabel(f"{s['ip']} · 已收推送 {s['outbox_count']} 项")
            meta.setStyleSheet(f"color: {p['TEXT_2']}; font-size: 11px;")
            info.addWidget(nm)
            info.addWidget(meta)
            rl.addLayout(info, 1)
            push = button("推送文件", "default", fixed_width=88)
            push.clicked.connect(lambda _, sid=s["id"]: self.push_files(sid))
            rl.addWidget(push)
            drop = button("断开", "ghost", fixed_width=64)
            drop.clicked.connect(lambda _, sid=s["id"], nm=s["name"]: self.drop_session(sid, nm))
            rl.addWidget(drop)
            self.sess_lay.addWidget(row)
        self.sess_lay.addStretch(1)

    def push_files(self, sid: str):
        files, _ = QFileDialog.getOpenFileNames(self, "选择要发送给手机的文件")
        if not files:
            return
        ok, msg, _n = self.be.mobile.push_files(sid, files)
        self.win.toast(msg)
        self.refresh_sessions()

    def drop_session(self, sid: str, name: str):
        if not confirm(self, "断开网页设备",
                       f"确定断开 {name}？其凭证立即失效，需重新扫码才能接入。",
                       ok_text="断开", danger=True, theme=self._theme):
            return
        self.be.mobile.revoke(sid)
        self.refresh_sessions()

    def closeEvent(self, e):
        e.accept()
