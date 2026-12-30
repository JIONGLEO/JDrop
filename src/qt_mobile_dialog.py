# -*- coding: utf-8 -*-
"""qt_mobile_dialog —— V4.15 手机互传弹窗（重排 + 原子一致刷新）。

二维码内容：``http://<本机IP>:<端口>/m/#c=<接入码>``（默认 5 分钟有效、单次兑换）

V4.15 的关键修复与精修：
- **一致性（修复旧缺陷）**：接入码 / 有效期 / 二维码 / 手动地址必须来自同一次
  原子读取。旧实现只刷倒计时——手机扫码兑换后服务端已轮换接入码，弹窗仍显示
  已作废的旧码，用户再扫必然失败。现在 `_tick` 复检 `pair_status()`，码被兑换或
  过期即整体重绘。
- **绑定网卡一致**：地址与首页使用同一 `qr_bind_ip`（多网卡机器不再两页不同 IP）。
- **密度**：左二维码、右接入信息，弹窗高度收紧，去掉无意义留白。
- **统一设备卡**：已接入手机改用与设备管理页同款 DeviceCard（按 device_id 归并
  会话、真实待领取计数），在线可推送/断开，离线折叠为详情/忘记/撤销授权。
署名：小囧同学
"""
from __future__ import annotations

import io
import time

from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QIcon, QPixmap, QGuiApplication
from PySide6.QtWidgets import (QDialog, QVBoxLayout, QHBoxLayout, QLabel, QFrame,
                               QScrollArea, QWidget, QFileDialog, QSizePolicy)

from qt_theme import (palette, FONT_BODY, FONT_MONO, W_BOLD, SP_2, SP_3)
from qt_widgets import button, app_logo_pixmap, ClickableFrame
from qt_device_card import DeviceCard, normalize_web
from qt_dialogs import confirm
import lan_core as core

QR_PX = 240          # 弹窗二维码尺寸：足够大，保证实际扫码成功率


def qr_pixmap(text: str, px: int = QR_PX) -> QPixmap:
    """segno 生成 QR（纯 Python，无额外运行时依赖链）。失败返回空图。"""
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
        self.resize(660, 600)
        self.setMinimumSize(560, 520)
        self.setWindowIcon(QIcon(app_logo_pixmap(64, self.devicePixelRatioF())))
        self._theme = "light"
        self._snapshot: dict = {}      # 同一次原子读取的码/址/有效期
        self._shown_sig = None         # 上次已绘制的签名，避免无谓重绘
        self._hist_expanded = False
        self._task_tick = 0

        lay = QVBoxLayout(self)
        lay.setContentsMargins(20, 16, 20, 14)
        lay.setSpacing(SP_3)
        t = QLabel("手机互传")
        t.setObjectName("h1")
        lay.addWidget(t)
        self.sub = QLabel("手机相机扫码即开网页，零安装；iPhone / Android 通用，可添加到主屏幕。")
        self.sub.setObjectName("muted")
        self.sub.setWordWrap(True)
        lay.addWidget(self.sub)

        # ---------- 上半：二维码 + 接入信息（左右分栏，减少留白） ----------
        body = QHBoxLayout()
        body.setSpacing(SP_3)
        qr_card = QFrame()
        qr_card.setObjectName("qrcard")
        ql = QVBoxLayout(qr_card)
        ql.setContentsMargins(10, 10, 10, 8)
        ql.setSpacing(SP_2)
        self.qr_label = QLabel()
        self.qr_label.setObjectName("qr_surface")   # 白底承托面：深色下不再像贴了块发光白板
        self.qr_label.setAlignment(Qt.AlignCenter)
        self.qr_label.setFixedSize(QR_PX + 12, QR_PX + 12)
        ql.addWidget(self.qr_label)
        hint = QLabel("用手机相机对准二维码")
        hint.setObjectName("tiny")
        hint.setAlignment(Qt.AlignCenter)
        ql.addWidget(hint)
        body.addWidget(qr_card, 0)

        right = QVBoxLayout()
        right.setSpacing(SP_2)
        self.addr_lbl = self._kv("访问地址", elide=True)
        self.code_lbl = self._kv("接入码", big=True)
        self.ttl_lbl = self._kv("有效期")
        right.addWidget(self._row(self.addr_lbl, "copy_addr"))
        right.addWidget(self._row(self.code_lbl, "copy_code"))
        right.addWidget(self._row(self.ttl_lbl, None))
        right.addSpacing(SP_2)
        ops = QHBoxLayout()
        ops.setSpacing(SP_2)
        self.refresh_btn = button("刷新接入码", "primary", fixed_width=124)
        self.refresh_btn.clicked.connect(self.new_code)
        ops.addWidget(self.refresh_btn)
        self.copy_all_btn = button("复制连接信息", "default", fixed_width=124)
        self.copy_all_btn.clicked.connect(self._copy_all_info)
        ops.addWidget(self.copy_all_btn)
        ops.addStretch(1)
        right.addLayout(ops)
        self.notice = QLabel("数据仅局域网直传，不经云端。⚠️ HTTP 明文传输：接入码是访问授权，"
                             "不是加密；请在可信 WiFi 下使用。")
        self.notice.setObjectName("muted")
        self.notice.setWordWrap(True)
        right.addWidget(self.notice)
        right.addStretch(1)
        body.addLayout(right, 1)
        lay.addLayout(body)

        # ---------- 下半：已接入手机（在线 + 折叠历史） ----------
        self.online_hdr = self._section_hdr("已接入的手机（在线）", 0)
        lay.addWidget(self.online_hdr)
        self.sess_area = QScrollArea()
        self.sess_area.viewport().setAutoFillBackground(False)
        self.sess_area.setWidgetResizable(True)
        self.sess_area.setFrameShape(QFrame.NoFrame)
        self.sess_area.setMaximumHeight(230)
        self.sess_host = QWidget()
        self.sess_lay = QVBoxLayout(self.sess_host)
        self.sess_lay.setContentsMargins(0, 0, 0, 0)
        self.sess_lay.setSpacing(SP_2)
        self.sess_host.setAutoFillBackground(False)
        self.sess_area.setWidget(self.sess_host)
        lay.addWidget(self.sess_area)

        self.hist_hdr = self._section_hdr("历史离线手机", 0, expandable=True)
        self.hist_hdr.clicked.connect(self._toggle_hist)
        lay.addWidget(self.hist_hdr)
        self.hist_host = QWidget()
        self.hist_lay = QVBoxLayout(self.hist_host)
        self.hist_lay.setContentsMargins(0, 0, 0, 0)
        self.hist_lay.setSpacing(SP_2)
        self.hist_host.hide()
        lay.addWidget(self.hist_host)

        # ---------- V5.3 / M-04：手机在途任务（实时查看与停止上传） ----------
        self.task_hdr = self._section_hdr("手机在途任务", 0)
        lay.addWidget(self.task_hdr)
        self.task_host = QWidget()
        self.task_lay = QVBoxLayout(self.task_host)
        self.task_lay.setContentsMargins(0, 0, 0, 0)
        self.task_lay.setSpacing(SP_2)
        lay.addWidget(self.task_host)

        bottom = QHBoxLayout()
        bottom.addStretch(1)
        close = button("关闭", "default", fixed_width=96)
        close.clicked.connect(self.close)
        bottom.addWidget(close)
        lay.addLayout(bottom)

        self._timer = QTimer(self)
        self._timer.setInterval(1000)
        self._timer.timeout.connect(self._tick)
        self._timer.start()

    # ---------------- 小部件 ----------------
    def _kv(self, title: str, big: bool = False, elide: bool = False):
        wrap = QWidget()
        h = QHBoxLayout(wrap)
        h.setContentsMargins(0, 0, 0, 0)
        h.setSpacing(SP_2)
        k = QLabel(title)
        k.setObjectName("tiny")
        k.setFixedWidth(58)
        v = QLabel("—")
        v.setObjectName("mob_big" if big else "mob_val")
        v.setTextInteractionFlags(Qt.TextSelectableByMouse)
        # 地址是单行 URL：折行会断成「…8766/ m/」这种难读形态，改省略 + tooltip 全文
        v.setWordWrap(not elide)
        wrap.elide_on = elide
        h.addWidget(k)
        h.addWidget(v, 1)
        wrap.value = v
        return wrap

    def _row(self, widget: QWidget, copy_key) -> QWidget:
        if copy_key is None:
            return widget
        btn = button("复制", "ghost", fixed_width=64)
        btn.clicked.connect(lambda _=False, w=widget: self._copy_text(w.value.text()))
        row = QHBoxLayout()
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(SP_2)
        row.addWidget(widget, 1)
        row.addWidget(btn)
        holder = QWidget()
        holder.setLayout(row)
        return holder

    def _section_hdr(self, title: str, count: int, expandable: bool = False) -> ClickableFrame:
        hdr = ClickableFrame()
        hdr.setObjectName("sechdr")
        hl = QHBoxLayout(hdr)
        hl.setContentsMargins(4, 6, 4, 6)
        hl.setSpacing(8)
        self._chev = QLabel("▸" if expandable else "")
        self._chev.setObjectName("sec_chevron")
        self._chev.setFixedWidth(14)
        title_lbl = QLabel(title)
        title_lbl.setObjectName("sec_title")
        badge = QLabel(str(count))
        badge.setObjectName("sec_badge")
        hl.addWidget(self._chev)
        hl.addWidget(title_lbl)
        hl.addWidget(badge)
        hl.addStretch(1)
        hdr._chevron = self._chev
        hdr._badge = badge
        return hdr

    def _copy_text(self, text: str):
        QGuiApplication.clipboard().setText(text)
        self.win.toast("已复制")

    def _toggle_hist(self):
        self._hist_expanded = not self._hist_expanded
        self.hist_host.setVisible(self._hist_expanded)
        self.hist_hdr._chevron.setText("▾" if self._hist_expanded else "▸")

    # ---------------- 原子一致的接入信息 ----------------
    def _bind_ip(self) -> str:
        """与首页同源：优先用户绑定的网卡 IP，避免两页二维码指向不同地址。"""
        return self.be.cfg.get("qr_bind_ip", "") or core.get_default_ip() or "127.0.0.1"

    def _pair_snapshot(self) -> dict:
        """一次性读取接入信息（码 / 有效期 / 地址），杜绝分开取值导致的错配。"""
        m = self.be.mobile
        st = m.pair_status()
        code = str(getattr(m, "pair_code", "") or "")
        port = self.be.http_port or core.HTTP_BASE_PORT
        ip = self._bind_ip()
        return {"code": code, "expires": float(st.get("expires", 0) or 0),
                "active": bool(st.get("active")), "ip": ip, "port": int(port),
                "url": f"http://{ip}:{port}/m/#c={code}"}

    def refresh_all(self):
        snap = self._pair_snapshot()
        if not snap["active"] or not snap["code"]:
            snap = self._regen()
        self._draw(snap)
        self.refresh_sessions()

    def _regen(self) -> dict:
        self.be.mobile.new_pair_code()
        return self._pair_snapshot()

    def new_code(self):
        """主动刷新：重新生成并整体重绘（码、地址、二维码、有效期同源）。"""
        snap = self._regen()
        self._draw(snap, force=True)
        self.win.toast("已生成新的接入码（旧码立即失效）")

    def _draw(self, snap: dict, force: bool = False):
        sig = (snap["code"], int(snap["expires"]), snap["ip"], snap["port"])
        if sig == self._shown_sig and not force:
            self._snapshot = snap
            return
        self._snapshot = snap
        self._shown_sig = sig
        pm = qr_pixmap(snap["url"], QR_PX)
        if pm.isNull():
            self.qr_label.setText("二维码生成失败（缺少 segno 库）\n请用手机浏览器手动输入右侧地址")
        else:
            self.qr_label.setPixmap(pm)
        self.addr_full = f"http://{snap['ip']}:{snap['port']}/m/"
        self.addr_lbl.value.setToolTip(self.addr_full)
        self._reflow()
        self.code_lbl.value.setText(snap["code"] or "—")
        self._tick()

    def _reflow(self):
        """按当前宽度省略长 URL（完整内容始终在 tooltip / 复制里）。"""
        try:
            from qt_widgets import elide
            lbl = self.addr_lbl.value
            full = getattr(self, "addr_full", "") or lbl.text()
            avail = max(110, lbl.width() or self.addr_lbl.width() - 90)
            lbl.setText(elide(full, avail, lbl.font()))
        except Exception:
            pass

    def resizeEvent(self, e):
        super().resizeEvent(e)
        QTimer.singleShot(0, self._reflow)

    def showEvent(self, e):
        super().showEvent(e)
        QTimer.singleShot(0, self._reflow)
        self.refresh_tasks()

    def refresh_tasks(self):
        """V5.3 / M-04：展示手机在途上传，支持桌面端直接停止。"""
        while self.task_lay.count():
            it = self.task_lay.takeAt(0)
            w = it.widget() if it else None
            if w:
                w.deleteLater()
        mgr = getattr(self.be, "mobile", None)
        active = []
        if mgr is not None:
            with mgr.lock:
                active = [dict(v) for v in mgr.uploads.values()
                          if v.get("state") in ("receiving", "pending")]
        self.task_hdr._badge.setText(str(len(active)))
        self.task_host.setVisible(bool(active))
        if not active:
            return
        for up in active[:12]:
            row = QHBoxLayout()
            row.setContentsMargins(0, 0, 0, 0)
            row.setSpacing(SP_2)
            nm = QLabel(f"{up.get('name', '')}  ·  "
                        f"{int(up.get('received') or 0) // 1024} / "
                        f"{int(up.get('size') or 0) // 1024} KB  ·  {up.get('state', '')}")
            nm.setObjectName("muted")
            nm.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
            row.addWidget(nm, 1)
            stop = button("停止", "danger", fixed_width=64)
            stop.clicked.connect(lambda _=False, u=up: self._stop_mobile_upload(u))
            row.addWidget(stop)
            self.task_lay.addLayout(row)

    def _stop_mobile_upload(self, up: dict):
        mgr = getattr(self.be, "mobile", None)
        if mgr is None:
            return
        sess = mgr.sessions.get(up.get("sid", ""))
        if sess is None:
            return
        ok, _, _ = mgr.upload_cancel(sess, up.get("uid", ""))
        self.win.toast("已停止手机上传并释放临时文件" if ok else "停止失败：任务可能已完成")
        self.refresh_tasks()

    def _tick(self):
        """每秒复检：过期 / 被兑换（服务端已轮换码）→ 整体重绘，不再展示旧码。"""
        snap = self._pair_snapshot()
        if not snap["active"] or not snap["code"]:
            snap = self._regen()
            self._draw(snap, force=True)
            self.refresh_sessions()
            return
        if snap["code"] != self._snapshot.get("code"):
            # 后台已轮换（例如另一处扫码兑换）→ 同步刷新，杜绝旧码残留
            self._draw(snap, force=True)
            return
        left = int(snap["expires"] - time.time())
        if left > 0:
            self.ttl_lbl.value.setText(f"{left // 60}:{left % 60:02d}（单次使用 · 仅限局域网）")
        self._task_tick += 1
        if self._task_tick % 2 == 0:
            self.refresh_tasks()
        else:
            self.ttl_lbl.value.setText("已过期，正在重新生成…")

    def _copy_all_info(self):
        snap = self._snapshot or self._pair_snapshot()
        QGuiApplication.clipboard().setText(
            f"地址：http://{snap['ip']}:{snap['port']}/m/\n接入码：{snap['code']}\n"
            f"完整链接：{snap['url']}")
        self.win.toast("已复制地址与接入码")

    # ---------------- 设备列表（统一卡片） ----------------
    def refresh_sessions(self):
        web = normalize_web(self.be, self.be.mobile.snapshot())
        online = [d for d in web if d["online"] and not d["revoked"]]
        offline = [d for d in web if not (d["online"] and not d["revoked"])]
        self._fill(self.sess_lay, online, online_state=True)
        self._fill(self.hist_lay, offline, online_state=False)
        self.online_hdr._badge.setText(str(len(online)))
        self.hist_hdr._badge.setText(str(len(offline)))
        self.hist_hdr.setVisible(len(offline) > 0)
        self.hist_host.setVisible(self._hist_expanded and len(offline) > 0)
        self.hist_hdr._chevron.setText("▾" if self._hist_expanded else "▸")

    def _fill(self, lay, items: list, online_state: bool):
        while lay.count():
            it = lay.takeAt(0)
            w = it.widget() if it else None
            if w:
                w.deleteLater()
        if not items:
            tip = QLabel("暂无手机接入。扫码后这里会显示手机，可直接向其推送文件。"
                         if online_state else "暂无历史离线手机。")
            tip.setObjectName("muted")
            tip.setWordWrap(True)
            lay.addWidget(tip)
            lay.addStretch(1)
            return
        for d in items:
            acts = []
            if online_state:
                acts.append(("推送文件", "soft",
                             lambda _=False, dd=dict(d): self._push(dd)))
                acts.append(("断开", "ghost",
                             lambda _=False, dd=dict(d): self._drop(dd)))
            else:
                acts.append(("忘记", "ghost",
                             lambda _=False, dd=dict(d): self._forget(dd)))
                acts.append(("撤销授权", "danger_soft",
                             lambda _=False, dd=dict(d): self._revoke(dd)))
            acts.append(("详情", "ghost",
                         lambda _=False, dd=dict(d): self._detail(dd)))
            lay.addWidget(DeviceCard(d, theme=self._theme, variant="compact", actions=acts))
        lay.addStretch(1)

    # ---------------- 动作（真实业务接口，不改协议） ----------------
    def _push(self, d: dict):
        sids = [x for x in (d.get("sids") or ([d["sid"]] if d.get("sid") else [])) if x]
        if not sids:
            self.win.toast("该手机当前没有可用会话")
            return
        files, _ = QFileDialog.getOpenFileNames(self, "选择要发送给手机的文件")
        if not files:
            return
        msg = ""
        for sid in sids:
            try:
                _ok, msg, _n = self.be.mobile.push_files(sid, files)
            except Exception as e:
                msg = f"推送失败：{str(e)[:60]}"
        self.win.toast(f"{msg}（{len(files)} 个文件 · {d['name']}）")
        self.refresh_sessions()

    def _drop(self, d: dict):
        if not confirm(self, "断开网页设备",
                       f"确定断开 {d['name']}？其会话凭证立即失效，需重新扫码接入。",
                       ok_text="断开", danger=True, theme=self._theme):
            return
        for sid in (d.get("sids") or [d.get("sid", "")]):
            if sid:
                self.be.mobile.revoke(sid)
        self.win.toast("已断开")
        self.refresh_sessions()

    def _forget(self, d: dict):
        for sid in (d.get("sids") or [d.get("sid", "")]):
            if sid:
                self.be.mobile.forget_session(sid)
        self.win.toast("已忘记该设备（历史会话已删除）")
        self.refresh_sessions()

    def _revoke(self, d: dict):
        did = d.get("identity", "")
        if not did or did.startswith("sid:"):
            self.win.toast("该会话无长期身份，直接断开即可")
            return
        if not confirm(self, "撤销授权",
                       f"撤销「{d['name']}」的授权后，其保存的登录凭证立即失效，"
                       f"需要重新扫码接入。文件与消息历史仍保留。确认撤销？",
                       ok_text="撤销授权", danger=True, theme=self._theme):
            return
        self.be.mobile.registry.revoke(did)
        for sid in (d.get("sids") or []):
            self.be.mobile.forget_session(sid)
        self.win.toast("授权已撤销；设备需重新扫码接入")
        self.refresh_sessions()

    def _detail(self, d: dict):
        """设备详情（真实字段：身份 / 会话 / 授权 / 待领取 / 最近活跃）。"""
        rec = {}
        try:
            rec = self.be.mobile.registry.get(d.get("identity", "")) or {}
        except Exception:
            rec = {}
        lines = [
            f"名称：{d.get('name', '')}",
            f"设备身份：{d.get('identity', '')}",
            f"当前会话：{d.get('sid') or '无活动会话'}",
            f"合并会话数：{len(d.get('sids') or [])}",
            f"平台：{d.get('platform', '')}",
            f"IP：{d.get('ip', '') or '未知'}",
            f"状态：{'在线' if d.get('online') else '离线'}",
            f"授权：{'已撤销' if d.get('revoked') else ('有效' if rec else '未登记')}",
            f"待领取文件：{int(d.get('pending', 0) or 0)} 个",
            f"最近活跃：{time.strftime('%Y-%m-%d %H:%M', time.localtime(d['last_seen'])) if d.get('last_seen') else '未知'}",
        ]
        from PySide6.QtWidgets import QMessageBox
        mb = QMessageBox(self)
        mb.setWindowTitle("手机设备详情")
        mb.setText("\n".join(lines))
        mb.setStandardButtons(QMessageBox.Close)
        mb.exec()
        self.refresh_sessions()

    # ---------------- 主题 ----------------
    def set_theme(self, theme: str):
        self._theme = theme
        p = palette(theme)
        self.setStyleSheet(
            f"QDialog#mobileDlg {{ background: {p['BG']}; }} "
            f"QLabel#mob_val {{ color: {p['TEXT']}; font-size: {FONT_BODY}px; "
            f"font-family: \"{FONT_MONO}\"; }} "
            f"QLabel#mob_big {{ color: {p['PRIMARY']}; font-size: 22px; font-weight: {W_BOLD}; "
            f"font-family: \"{FONT_MONO}\"; letter-spacing: 2px; }} ")
        self.refresh_sessions()

    def closeEvent(self, e):
        e.accept()
