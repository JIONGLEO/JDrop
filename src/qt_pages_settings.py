# -*- coding: utf-8 -*-
"""qt_pages_settings —— V4.8.0 设置页（飞书式）。

左：分组导航（个人资料 / 接收与传输 / 局域网设备 / 本机信息 / 网络诊断 / 消息与通知 /
    外观与常规 / 关于软件）；
右：内容区，每页由若干「卡片分组」组成（标题 + 若干 SettingRow）。
署名：小囧同学
"""
from __future__ import annotations

import socket
from pathlib import Path

from PySide6.QtCore import Qt, QSize, QTimer, Signal, QPoint, QRectF
from PySide6.QtGui import QIcon, QFont, QPixmap, QPainter, QColor, QBrush, QPen
from PySide6.QtWidgets import (QWidget, QVBoxLayout, QHBoxLayout, QLabel, QFrame, QLineEdit,
                               QStackedWidget, QScrollArea, QSizePolicy, QButtonGroup, QSpinBox,
                               QDoubleSpinBox, QComboBox, QCheckBox, QRadioButton, QFileDialog,
                               QGridLayout, QToolButton, QTextEdit, QDialog, QDialogButtonBox)

import qt_icons
import qt_theme
from qt_theme import palette, SP_2, SP_1, SP_3, SP_4
from qt_widgets import (Avatar, button, icon_button, set_tool_icon, Switch, EmptyState, hline,
                        SettingRow, clear_layout, elide, avatar_pixmap, app_logo_pixmap,
                        scroll_area, Combo)
from qt_models import member_view, MemberModel
from qt_backend import (save_config, clamp_display_name, POLICY_OPEN, POLICY_ASK,
                        POLICY_CONDITIONAL, POLICY_LABELS, POLICY_MODES, load_json, save_json_atomic,
                        RECV_RECORDS_PATH, SENT_RECORDS_PATH, APP_NAME, APP_VERSION)
import avatar_library
import lan_core as core


GROUPS = ["个人资料", "接收与传输", "本机信息",
          "自检与优化", "消息与通知", "外观与常规", "关于软件"]
GROUP_ICONS = ["user", "download", "pc", "shield", "bell", "brush", "info"]


def card(title: str = "", desc: str = "", parent=None):
    """返回 (QFrame, 内容 QVBoxLayout)。"""
    c = QFrame(parent)
    c.setObjectName("card")
    cl = QVBoxLayout(c)
    cl.setContentsMargins(20, 16, 20, 16)
    cl.setSpacing(4)
    if title:
        t = QLabel(title)
        t.setObjectName("h2")
        cl.addWidget(t)
    if desc:
        d = QLabel(desc)
        d.setObjectName("muted")
        d.setWordWrap(True)
        cl.addWidget(d)
    return c, cl


class SettingsPage(QWidget):
    def __init__(self, win):
        super().__init__()
        self.win = win
        self.be = win.be
        self._theme = "light"
        # V4.9.9.1：头像背景色选择态（normalize 处理旧配置无该键）
        self._pick_bg = avatar_library.normalize_bg(win.be.cfg.get("avatar_bg"))
        lay = QHBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)   # 导轨页：外层零边距，内边距由 rail/content 各自负责
        # 左侧分组
        rail = QFrame()
        rail.setObjectName("sidebar")
        rail.setFixedWidth(196)
        rl = QVBoxLayout(rail)
        rl.setContentsMargins(SP_3, SP_4, SP_3, SP_3)
        rl.setSpacing(SP_1)
        t = QLabel("设置")
        t.setObjectName("h2")
        rl.addWidget(t)
        self.find_setting = QLineEdit()
        self.find_setting.setPlaceholderText("查找设置")
        self.find_setting.setClearButtonEnabled(True)
        self.find_setting.textChanged.connect(self._filter_groups)
        rl.addWidget(self.find_setting)
        self.no_setting = QLabel("没有匹配项")
        self.no_setting.hide()
        rl.addWidget(self.no_setting)
        self.group_btns: list = []
        for i, (g, ic) in enumerate(zip(GROUPS, GROUP_ICONS)):
            b = QToolButton()
            b.setObjectName("nav")
            b.setText(g)
            b.setToolButtonStyle(Qt.ToolButtonTextBesideIcon)
            b.setCheckable(True)
            b.setCursor(Qt.PointingHandCursor)
            b.setFixedHeight(36)
            b.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
            b.clicked.connect(lambda _, idx=i: self.switch(idx))
            rl.addWidget(b)
            self.group_btns.append(b)
        rl.addStretch(1)
        lay.addWidget(rail)
        # 右侧
        self.stack = QStackedWidget()
        lay.addWidget(self.stack, 1)
        self._build_profile()
        self._build_transfer()
        # V4.9.8：「局域网设备」分组整体移植为独立设备页（左导航【设备】）
        self._build_hardware()
        self._build_diagnostic()
        self._build_notify()
        self._build_appearance()
        self._build_about()
        self.switch(0)
        self.set_theme(self._theme)

    # ------------------------------------------------------------------
    def _page(self) -> QVBoxLayout:
        host = QWidget()
        host.setObjectName("pagebg")
        l = QVBoxLayout(host)
        l.setContentsMargins(28, 20, 28, 20)
        l.setSpacing(14)
        l.setSizeConstraint(QVBoxLayout.SetMinimumSize)
        sa = scroll_area(host)
        self.stack.addWidget(sa)
        return l

    def set_theme(self, theme: str):
        self._theme = theme
        p = palette(theme)
        for b, ic in zip(self.group_btns, GROUP_ICONS):
            color = p["PRIMARY"] if b.isChecked() else p["TEXT_2"]
            set_tool_icon(b, ic, color, 18)
            b.setIconSize(QSize(18, 18))
        self._update_picker()

    def _filter_groups(self, text):
        hints = ["头像 昵称 颜色", "目录 上限 归档 信任 手机", "硬件 系统",
                 "诊断 修复 网络 空间 磁盘", "静音 提示音 托盘", "主题 启动 深色", "更新 版本"]
        hits = []
        for i, b in enumerate(self.group_btns):
            match = text.strip() in GROUPS[i] + hints[i]
            b.setVisible(match)
            if match:
                hits.append(i)
        self.no_setting.setVisible(not hits)
        if hits and self.stack.currentIndex() not in hits:
            self.switch(hits[0])

    def switch(self, idx: int):
        if self.group_btns[idx].isHidden() and self.find_setting.text():
            self.find_setting.clear()
        self.stack.setCurrentIndex(idx)
        p = palette(self._theme)
        for i, b in enumerate(self.group_btns):
            b.setChecked(i == idx)
            set_tool_icon(b, GROUP_ICONS[i], p["PRIMARY"] if i == idx else p["TEXT_2"], 18)
        if idx == 2:
            self.be.request_hardware()
            self.update_hardware()
        if idx == 3:
            self.diag_text.setPlainText(self.be.diagnostic_text)
            self.update_diagnostic()

    # ------------------------------------------------------------------
    # 兼容转发：设备管理已移植到独立设备页（qt_pages_devices.DevicesPage）
    # ------------------------------------------------------------------
    def refresh_devices(self):
        try:
            self.win.devices_page.refresh_devices()
        except Exception:
            pass

    def refresh_web_devices(self):
        try:
            self.win.devices_page.refresh_web_devices()
        except Exception:
            pass

    # ==================================================================
    # 个人资料
    # ==================================================================
    def _build_profile(self):
        l = self._page()
        c, cl = card("个人资料", "显示在同事的会话列表与消息气泡旁")
        l.addWidget(c)
        r = SettingRow("昵称", "留空则使用电脑名")
        self.nick = QLineEdit()
        self.nick.setFixedHeight(32)
        self.nick.setPlaceholderText(socket.gethostname())
        self.nick.setText(self.be.cfg.get("nickname", ""))
        r.add(self.nick)
        cl.addWidget(r)
        cfg = self.be.cfg
        self._pick_aid = avatar_library.normalize_avatar(cfg.get("avatar_id"))
        self._pick_pal = avatar_library.normalize_eye_color(cfg.get("eye_color_id"))
        r = SettingRow("头像", "")
        self.avatar_preview = Avatar(56)
        r.add(self.avatar_preview)
        cl.addWidget(r)
        # 头像网格
        grid = QGridLayout()
        grid.setSpacing(6)
        self.avatar_btns: dict = {}
        for i, aid in enumerate(avatar_library.AVATAR_IDS):
            b = QToolButton()
            b.setObjectName("icon_btn")
            b.setCheckable(True)
            b.setFixedSize(56, 56)
            b.setCursor(Qt.PointingHandCursor)
            b.setToolTip(avatar_library.AVATAR_NAMES.get(aid, aid))
            b.clicked.connect(lambda _, a=aid: self._pick_avatar(a))
            grid.addWidget(b, i // 6, i % 6)
            self.avatar_btns[aid] = b
        for c in range(6):   # V4.9.3：列按按钮尺寸紧凑排布，右侧留白而非均分整行
            grid.setColumnMinimumWidth(c, 62)
        grid.setColumnStretch(6, 1)
        cl.addLayout(grid)
        # V4.10：头像配色与背景色 UI 停用（保留历史配置与数据兼容；
        # 保存时不再修改 eye_color_id / avatar_bg，已有值原样保留并广播）
        self._pick_bg = avatar_library.normalize_bg(cfg.get("avatar_bg"))
        row = QHBoxLayout()
        row.addStretch(1)
        save = button("保存资料", "primary", fixed_width=110)
        save.clicked.connect(self.save_profile)
        row.addWidget(save)
        cl.addLayout(row)
        l.addStretch(1)

    def _pick_avatar(self, aid):
        self._pick_aid = aid
        self._update_picker()
        # V4.13：点头像即刻应用并同步首页（不再依赖单独点“保存资料”）
        self._persist_self_profile(toast=False)

    def _persist_self_profile(self, toast: bool = True):
        """把当前选择的头像/配色写入配置、广播、并立即刷新首页身份条与消息列表。"""
        cfg = self.be.cfg
        cfg["avatar_id"] = self._pick_aid
        cfg["eye_color_id"] = self._pick_pal
        cfg["avatar_bg"] = self._pick_bg
        cfg["profile_revision"] = int(cfg.get("profile_revision", 0) or 0) + 1
        save_config(cfg)
        try:
            self.be.discovery.set_profile({
                "avatar_id": cfg["avatar_id"], "eye_color_id": cfg["eye_color_id"],
                "avatar_bg": cfg["avatar_bg"],
                "profile_revision": cfg["profile_revision"]})
        except Exception:
            pass
        # 首页身份条（本人头像）立即重绘——修复设置头像后首页不同步
        try:
            self.win.home_page._render_top_me(self.win.theme_name)
        except Exception:
            pass
        try:
            self.win.msg_page.refresh_list()
        except Exception:
            pass
        if toast:
            self.win.toast("资料已保存")

    def save_profile(self):
        cfg = self.be.cfg
        nick = self.nick.text().strip()
        cfg["nickname"] = clamp_display_name(nick) if nick else ""
        self.be.host_name = cfg["nickname"] or socket.gethostname()
        self._persist_self_profile(toast=True)

    def _update_picker(self):
        if not hasattr(self, "avatar_preview"):
            return
        theme = self._theme
        self.avatar_preview.set_peer({"avatar_id": self._pick_aid,
                                      "eye_color_id": self._pick_pal,
                                      "avatar_bg": self._pick_bg}, theme)
        for aid, b in self.avatar_btns.items():
            pm = avatar_pixmap({"avatar_id": aid}, 44, theme,
                               b.devicePixelRatioF() if b.screen() else 1.0)
            b.setIcon(QIcon(pm))
            b.setIconSize(QSize(44, 44))
            b.setChecked(aid == self._pick_aid)

    # ==================================================================
    # 接收与传输
    # ==================================================================
    def _build_transfer(self):
        l = self._page()
        c, cl = card("接收", "同事向你发送文件时的策略")
        l.addWidget(c)
        r = SettingRow("接收策略", "")
        self.policy_group = QButtonGroup(self)
        cur = self.be.cfg.get("receive_mode", POLICY_OPEN)
        for mode in POLICY_MODES:
            rb = QRadioButton(POLICY_LABELS[mode])
            rb.setChecked(mode == cur)
            self.policy_group.addButton(rb)
            rb.setProperty("mode", mode)
            r.add(rb)
        cl.addWidget(r)
        r = SettingRow("接收目录", "文件默认保存位置")
        self.share_edit = QLineEdit(self.be.cfg.get("share_dir", ""))
        self.share_edit.setFixedHeight(32)
        self.share_edit.setMinimumWidth(160)
        r.add(self.share_edit)
        browse = button("浏览", "default", fixed_width=64)
        browse.clicked.connect(self.pick_share_dir)
        r.add(browse)
        cl.addWidget(r)
        r = SettingRow("单文件上限", "超过此大小的文件将被拒绝接收")
        self.max_spin = QDoubleSpinBox()
        self.max_spin.setRange(0.1, 100.0)
        self.max_spin.setSuffix(" GB")
        # V4.15.1 F2：默认值与校验侧（core/fs.single_file_limit_bytes 用 SINGLE_FILE_MAX_BYTES=20GB）同源，不再各自写死
        from core.constants import SINGLE_FILE_MAX_BYTES as _SFB
        self.max_spin.setValue(float(self.be.cfg.get(
            "single_file_max_gb", _SFB / 1024 ** 3)))
        self.max_spin.setFixedHeight(32)
        r.add(self.max_spin)
        cl.addWidget(r)
        r = SettingRow("按类别归档", "自动按 图片 / 文档 / 视频 等子目录存放")
        self.archive_sw = Switch(bool(self.be.cfg.get("archive_by_category", True)))
        r.add(self.archive_sw)
        cl.addWidget(r)
        r = SettingRow("临时网页分享", "允许局域网内通过浏览器链接下载（30 分钟有效）")
        self.web_sw = Switch(bool(self.be.cfg.get("web_share_enabled", True)))
        r.add(self.web_sw)
        cl.addWidget(r)
        # V4.10-beta4：同网段设备默认互信开关
        r = SettingRow("局域网设备自动互信", "同一子网内的 JDrop 电脑自动加入可信接收目标，无需手动授权；跨网段仍需确认")
        self.auto_trust_sw = Switch(bool(self.be.cfg.get("lan_auto_trust", True)))
        r.add(self.auto_trust_sw)
        cl.addWidget(r)
        row = QHBoxLayout()
        row.addStretch(1)
        save = button("保存设置", "primary", fixed_width=110)
        save.clicked.connect(self.save_transfer)
        row.addWidget(save)
        cl.addLayout(row)
        l.addStretch(1)

    def pick_share_dir(self):
        d = QFileDialog.getExistingDirectory(self, "选择接收目录", self.share_edit.text())
        if d:
            self.share_edit.setText(d)

    def save_transfer(self):
        cfg = self.be.cfg
        btn = self.policy_group.checkedButton()
        if btn:
            cfg["receive_mode"] = btn.property("mode")
        cfg["share_dir"] = self.share_edit.text().strip() or cfg["share_dir"]
        cfg["single_file_max_gb"] = self.max_spin.value()
        cfg["archive_by_category"] = self.archive_sw.isChecked()
        cfg["web_share_enabled"] = self.web_sw.isChecked()
        cfg["lan_auto_trust"] = self.auto_trust_sw.isChecked()
        save_config(cfg)
        self.be.discovery.update_policy(cfg["receive_mode"])
        Path(cfg["share_dir"]).mkdir(parents=True, exist_ok=True)
        self.win.toast("设置已保存")

    # ==================================================================
    # 局域网设备
    # ==================================================================
    # ==================================================================
    # 本机信息
    # ==================================================================
    def _build_hardware(self):
        l = self._page()
        c, cl = card("本机信息", "设备名 / IP / 硬件 / 服务端口；随主题卡片式呈现")
        l.addWidget(c)
        # V4.10-beta2：QTextEdit 纯文本 → QGridLayout 信息网格（与设备页
        # 本机卡片一致的卡片式 UI）
        host = QWidget()
        self.hw_grid = QGridLayout(host)
        self.hw_grid.setContentsMargins(4, 4, 4, 4)
        self.hw_grid.setHorizontalSpacing(24)
        self.hw_grid.setVerticalSpacing(8)
        self.hw_grid.setColumnStretch(1, 1)
        self.hw_grid.setColumnStretch(3, 1)
        self.hw_lbls: dict = {}
        cl.addWidget(host)
        row = QHBoxLayout()
        row.addStretch(1)
        copy_btn = button("复制本机信息", "default", icon="copy", fixed_width=130)
        copy_btn.clicked.connect(self._copy_hardware)
        row.addWidget(copy_btn)
        cl.addLayout(row)
        l.addStretch(1)

    def _copy_hardware(self):
        from PySide6.QtGui import QGuiApplication
        lines = [f"{a}：{b}" for a, b in self._hw_rows]
        QGuiApplication.clipboard().setText("\n".join(lines))
        self.win.toast("本机信息已复制（不含授权令牌）")

    def _hw_put(self, r, c, name, value):
        nm = QLabel(name)
        nm.setObjectName("muted")
        val = QLabel(str(value))
        # V4.15：IP / 设备 ID / 端口一类的机器值统一等宽，纵向可对齐易读
        val.setObjectName("dev_ip" if any(k in name for k in
                        ("IP", "ID", "端口", "地址", "版本", "MAC")) else "muted")
        val.setTextInteractionFlags(Qt.TextSelectableByMouse)
        val.setWordWrap(True)
        self.hw_grid.addWidget(nm, r, c * 2)
        self.hw_grid.addWidget(val, r, c * 2 + 1)
        self.hw_lbls[name] = val

    def update_hardware(self):
        data = self.be.hardware
        if not data:
            return
        info, disk, address = data
        info = info or {}
        rows = [("设备名", self.be.host_name), ("本机 IP", address),
                ("接收目录剩余空间", disk), ("服务端口", str(self.be.http_port or "未启动"))]
        keymap = [("os_name", "操作系统"), ("os_version", "系统版本"), ("arch", "系统架构"),
                  ("cpu_model", "处理器"), ("memory_total", "内存"), ("uptime_seconds", "已运行")]
        for key, label in keymap:
            v = info.get(key)
            if v in (None, ""):
                continue
            if key == "memory_total":
                try:
                    v = f"{int(v) / 1024 ** 3:.1f} GB"
                except (TypeError, ValueError):
                    pass
            elif key == "uptime_seconds":
                try:
                    sec = int(v)
                    d, rem = divmod(sec, 86400)
                    h, rem = divmod(rem, 3600)
                    m = rem // 60
                    v = (f"{d} 天 " if d else "") + (f"{h} 小时 " if h or d else "") + f"{m} 分钟"
                except (TypeError, ValueError):
                    pass
            rows.append((label, str(v)))
        for k, v in info.items():
            if k not in dict(keymap) and k != "hostname" and v not in (None, ""):
                rows.append((k, str(v)))
        self._hw_rows = rows
        # 网格重排（信息可能增量变化）
        while self.hw_grid.count():
            it = self.hw_grid.takeAt(0)
            w = it.widget()
            if w:
                w.deleteLater()
        self.hw_lbls.clear()
        for i, (a, b) in enumerate(rows):
            self._hw_put(i // 2, i % 2, a, b)

    # ==================================================================
    # 网络诊断
    # ==================================================================
    disk_result = Signal(str, float, str)

    def _probe_disk(self):
        import threading, tempfile, shutil
        path = str(self.be.cfg["share_dir"])
        if hasattr(self, "_free"):
            del self._free
        self.disk_apply.setEnabled(False)
        self.disk_check.setEnabled(False)
        self.disk_status.setText("正在测试接收目录…")
        def run():
            try:
                with tempfile.NamedTemporaryFile(dir=path) as f:
                    f.write(b"JDrop" * 8192)
                    f.seek(0)
                    if f.read() != b"JDrop" * 8192:
                        raise IOError("写入与读取内容不一致")
                free = shutil.disk_usage(path).free / 2**30
                self.disk_result.emit(path, free, "")
            except Exception as exc:
                self.disk_result.emit(path, 0., str(exc))
        threading.Thread(target=run, daemon=True).start()

    def _disk_done(self, path, free, error):
        self.disk_check.setEnabled(True)
        self.disk_apply.setEnabled(False)
        if error or path != str(self.be.cfg["share_dir"]):
            self.disk_status.setText(error or "目录已变更，请重新检测")
            return
        self._tested_path = path
        self._free = free
        self._recommend()

    def _recommend(self):
        if not hasattr(self, "_free") or not self.disk_check.isEnabled():
            return
        cap = min(100., int((self._free - self.reserve.value()) * 10) / 10)
        self.disk_status.setToolTip(self._tested_path)
        self.disk_status.setText(f"读写通过  ·  可用 {self._free:.2f} GB  ·  " +
            (f"建议上限 {cap:.1f} GB" if cap >= .1 else "空间不足，请清理或降低预留"))
        self.disk_apply.setEnabled(cap >= .1)
        if cap >= .1:
            self.limit.setMaximum(cap)
            self.limit.setValue(min(self.max_spin.value(), cap))

    def _apply_disk(self):
        if self._tested_path != str(self.be.cfg["share_dir"]):
            self._probe_disk()
            return
        changes = dict(single_file_max_gb=self.limit.value(), reserve_gb=self.reserve.value())
        if not save_config({**self.be.cfg, **changes}):
            self.win.toast("配置写入失败")
            return
        self.be.cfg.update(changes)
        self.max_spin.setValue(self.limit.value())
        self.win.toast("已保存单文件上限和预留偏好")

    def _build_diagnostic(self):
        l = self._page()
        c, cl = card("接收空间", "按当前可用空间减去预留量计算上限，最高 100 GB。不会锁定磁盘空间。")
        l.addWidget(c)
        self.disk_status = QLabel("检测已保存的接收目录，测试文件会自动删除")
        self.disk_status.setWordWrap(True)
        self.disk_status.setTextFormat(Qt.PlainText)
        cl.addWidget(self.disk_status)
        # V5.3.1：两列规整表单，标签在上、输入框在下，杜绝控件挤压与重叠
        from PySide6.QtWidgets import QGridLayout
        form = QGridLayout()
        form.setContentsMargins(0, 6, 0, 6)
        form.setHorizontalSpacing(16)
        form.setVerticalSpacing(4)
        self.reserve = QDoubleSpinBox()
        self.reserve.setRange(0, 9999)
        try:
            self.reserve.setValue(float(self.be.cfg.get("reserve_gb", 5)))
        except (TypeError, ValueError, OverflowError):
            self.reserve.setValue(5)
        self.reserve.valueChanged.connect(self._recommend)
        self.reserve.setSuffix(" GB")
        self.limit = QDoubleSpinBox()
        self.limit.setRange(.1, 100)
        self.limit.setValue(self.max_spin.value())
        self.limit.setSuffix(" GB")
        form.addWidget(QLabel("预留空间"), 0, 0)
        form.addWidget(self.reserve, 1, 0)
        form.addWidget(QLabel("单文件上限"), 0, 1)
        form.addWidget(self.limit, 1, 1)
        form.setColumnStretch(0, 1)
        form.setColumnStretch(1, 1)
        cl.addLayout(form)
        self.disk_check = button("检测空间", "soft", fixed_width=96)
        self.disk_check.clicked.connect(self._probe_disk)
        self.disk_result.connect(self._disk_done)
        self.disk_apply = button("应用设置", "primary", fixed_width=96)
        self.disk_apply.setEnabled(False)
        self.disk_apply.clicked.connect(self._apply_disk)
        controls = QHBoxLayout()
        controls.addStretch(1)
        controls.addWidget(self.disk_check)
        controls.addWidget(self.disk_apply)
        cl.addLayout(controls)
        c, cl = card("网络诊断与修复", "检测网卡、UDP 广播、TCP 监听、防火墙规则；仅「一键修复」会结束残留 JDrop 进程")
        l.addWidget(c)
        row = QHBoxLayout()
        row.addStretch(1)
        self.detect_btn = button("全面自检", "primary", fixed_width=96)
        self.detect_btn.clicked.connect(lambda: (self.disk_check.click(), self.be.diagnose(False), self.update_diagnostic()))
        self.repair_btn = button("一键修复", "default", fixed_width=96)
        self.repair_btn.clicked.connect(lambda: (self.be.diagnose(True), self.update_diagnostic()))
        row.addWidget(self.detect_btn)
        row.addWidget(self.repair_btn)
        cl.addLayout(row)
        # V4.15：诊断结果结构化状态卡片（异常项一眼可见，原始文本可展开/复制）
        tools = QHBoxLayout()
        tools.setSpacing(8)
        self.diag_copy_btn = button("复制诊断文本", "ghost", fixed_width=112)
        self.diag_copy_btn.clicked.connect(self._copy_diag_text)
        tools.addWidget(self.diag_copy_btn)
        self.diag_raw_btn = button("查看原始日志", "ghost", fixed_width=112)
        self.diag_raw_btn.setCheckable(True)
        self.diag_raw_btn.toggled.connect(self._toggle_diag_raw)
        tools.addWidget(self.diag_raw_btn)
        tools.addStretch(1)
        self.diag_summary = QLabel("尚未检测")
        self.diag_summary.setObjectName("muted")
        tools.addWidget(self.diag_summary)
        cl.addLayout(tools)

        # V4.15：诊断结果直接铺在可滚动的设置页里——此前套了一层 QScrollArea，
        # 形成「页面滚动 + 卡片滚动」双滚动，最后一组看起来像被裁切
        self.diag_host = QWidget()
        self.diag_lay = QVBoxLayout(self.diag_host)
        self.diag_lay.setContentsMargins(0, 0, 0, 0)
        self.diag_lay.setSpacing(SP_2)
        cl.addWidget(self.diag_host)

        self.diag_text = QTextEdit()
        self.diag_text.setReadOnly(True)
        self.diag_text.setMinimumHeight(280)
        self.diag_text.setPlainText(self.be.diagnostic_text)
        self.diag_text.hide()
        cl.addWidget(self.diag_text)
        l.addStretch(1)

    def _copy_diag_text(self):
        from PySide6.QtGui import QGuiApplication
        QGuiApplication.clipboard().setText(self.be.diagnostic_text)
        self.win.toast("诊断文本已复制")

    def _toggle_diag_raw(self, on: bool):
        self.diag_text.setVisible(on)
        self.diag_host.setVisible(not on)

    def _render_diag(self):
        """按分组渲染状态卡片；异常/警告排在前，便于先看到问题。"""
        from qt_widgets import clear_layout
        items = list(getattr(self.be, "diagnostic_items", []) or [])
        clear_layout(self.diag_lay)
        if not items:
            # 未检测时不是一句「尚未检测」，而是列出将要检测的项目，
            # 让用户在点按钮前就知道覆盖范围（避免空壳页面）
            hint = QLabel("点击上方「全面自检」检查以下项目（诊断不会修改任何系统设置）：")
            hint.setObjectName("muted")
            hint.setWordWrap(True)
            self.diag_lay.addWidget(hint)
            c = card("检测范围", "")
            cl2 = c[1]
            for g, desc in (("网卡枚举", "本机网卡、网段、广播地址与配置文件类型"),
                            ("设备发现（UDP）", f"监听端口 {core.DISCOVERY_PORT} 与广播发送是否成功"),
                            ("Web 传输服务", "本机 HTTP 端口监听状态"),
                            ("端口占用", "占用端口的进程是否为本程序、是否存在残留 JDrop 进程"),
                            ("跨设备连通", "到已知设备的 TCP 可达性"),
                            ("本地存储", "数据目录读写自检"),
                            ("防火墙", "当前配置的入站规则数量（只读，不修改）")):
                r = QHBoxLayout()
                r.setSpacing(8)
                dot = QLabel("○")
                dot.setObjectName("diag_dot_warn")
                lab = QLabel(g)
                lab.setObjectName("row_title")
                det = QLabel(desc)
                det.setObjectName("muted")
                det.setWordWrap(True)
                r.addWidget(dot)
                r.addWidget(lab)
                r.addWidget(det, 1)
                cl2.addLayout(r)
            self.diag_lay.addWidget(c[0])
            self.diag_summary.setText("等待检测")
            self.diag_lay.addStretch(1)
            return
        order = {"err": 0, "warn": 1, "ok": 2, "info": 3}
        groups: dict = {}
        for it in items:
            groups.setdefault(it["group"], []).append(it)
        ranked = sorted(groups.items(),
                        key=lambda kv: min(order.get(x["level"], 3) for x in kv[1]))
        n_err = sum(1 for x in items if x["level"] == "err")
        n_warn = sum(1 for x in items if x["level"] == "warn")
        n_info = sum(1 for x in items if x["level"] == "info")
        self.diag_summary.setText(
            f"异常 {n_err} 项 · 注意 {n_warn} 项 · "
            f"正常 {len(items) - n_err - n_warn - n_info} 项")
        for gname, rows in ranked:
            worst = min(rows, key=lambda x: order.get(x["level"], 3))["level"]
            cw, cl2 = card(gname, "")
            cw.setObjectName("diagcard")
            for it in rows:
                roww = QHBoxLayout()
                roww.setSpacing(8)
                dot = QLabel({"ok": "●", "warn": "●", "err": "●"}.get(it["level"], "●"))
                dot.setObjectName({"ok": "statchip_dot_ok", "warn": "statchip_dot_warn",
                                   "err": "diag_dot_err"}.get(it["level"], "muted"))
                lab = QLabel(it["label"])
                lab.setObjectName("row_title")
                det = QLabel(it["detail"])
                det.setObjectName("muted")
                det.setWordWrap(True)
                roww.addWidget(dot)
                roww.addWidget(lab)
                roww.addWidget(det, 1)
                cl2.addLayout(roww)
            self.diag_lay.addWidget(cw)
        self.diag_lay.addStretch(1)

    def update_diagnostic(self):
        self.diag_text.setPlainText(self.be.diagnostic_text)
        try:
            self._render_diag()
        except Exception:
            pass
        running = self.be.diagnostic_running
        self.detect_btn.setEnabled(not running)
        self.repair_btn.setEnabled(not running)

    # ==================================================================
    # 消息与通知
    # ==================================================================
    def _build_notify(self):
        l = self._page()
        c, cl = card("消息与通知")
        l.addWidget(c)
        r = SettingRow("提示音", "收到消息 / 文件时播放")
        self.sound_sw = Switch(bool(self.be.cfg.get("message_sound", True)))
        self.sound_sw.toggled.connect(lambda _: self._save_notify())
        r.add(self.sound_sw)
        cl.addWidget(r)
        r = SettingRow("勿扰模式", "不弹系统通知、不响铃，未读仍会计数")
        self.mute_sw = Switch(bool(self.be.cfg.get("message_mute", False)))
        self.mute_sw.toggled.connect(lambda _: self._save_notify())
        r.add(self.mute_sw)
        cl.addWidget(r)
        r = SettingRow("关闭窗口时最小化到托盘", "关闭按钮不退出程序，双击托盘图标恢复")
        self.tray_sw = Switch(bool(self.be.cfg.get("tray_on_close", True)))
        self.tray_sw.toggled.connect(lambda _: self._save_notify())
        r.add(self.tray_sw)
        cl.addWidget(r)
        l.addStretch(1)

    def _save_notify(self):
        cfg = self.be.cfg
        cfg["message_sound"] = self.sound_sw.isChecked()
        cfg["message_mute"] = self.mute_sw.isChecked()
        cfg["tray_on_close"] = self.tray_sw.isChecked()
        save_config(cfg)

    # ==================================================================
    # 外观与常规
    # ==================================================================
    def _build_appearance(self):
        l = self._page()
        c, cl = card("外观")
        l.addWidget(c)
        r = SettingRow("主题", "")
        self.theme_combo = Combo()
        self.theme_combo.setFixedHeight(32)
        for val, lab in [("light", "浅色"), ("dark", "深色"), ("system", "跟随系统")]:
            self.theme_combo.addItem(lab, val)
        idx = self.theme_combo.findData(self.be.cfg.get("theme_mode", "light"))
        if idx >= 0:
            self.theme_combo.setCurrentIndex(idx)
        self.theme_combo.currentIndexChanged.connect(self._apply_theme)
        r.add(self.theme_combo)
        cl.addWidget(r)
        r = SettingRow("高 DPI", "由 Qt 自动按系统缩放比例渲染，无需额外设置")
        lab = QLabel("已启用")
        lab.setObjectName("pill_ok")
        r.add(lab)
        cl.addWidget(r)
        # V4.11.1：开机自动启动（默认开启）
        r = SettingRow("开机自动启动", "登录系统后自动在后台运行 JDrop，最小化到托盘")
        self.autostart_sw = Switch(bool(self.be.cfg.get("auto_start", True)))
        self.autostart_sw.toggled.connect(self._set_autostart)
        r.add(self.autostart_sw)
        cl.addWidget(r)
        l.addStretch(1)

    def _set_autostart(self, enabled: bool):
        """切换开机自启动：先落 OS，再存配置；失败回滚开关。"""
        import autostart
        prev = bool(self.be.cfg.get("auto_start", True))
        try:
            autostart.set_enabled(enabled)
        except OSError as e:
            self.autostart_sw.blockSignals(True)
            self.autostart_sw.setChecked(prev)
            self.autostart_sw.blockSignals(False)
            self.win.toast(f"开机自启动设置失败：{e}")
            return
        self.be.cfg["auto_start"] = enabled
        save_config(self.be.cfg)
        self.win.toast("已开启开机自动启动" if enabled else "已关闭开机自动启动")

    def _apply_theme(self):
        mode = self.theme_combo.currentData()
        self.be.cfg["theme_mode"] = mode
        save_config(self.be.cfg)
        self.win.apply_theme(mode)

    # ==================================================================
    # 关于
    # ==================================================================
    def _build_about(self):
        l = self._page()
        c, cl = card()
        l.addWidget(c)
        logo = QLabel()
        logo.setAlignment(Qt.AlignCenter)
        self._logo_lbl = logo
        cl.addWidget(logo)
        nm = QLabel(APP_NAME)
        nm.setObjectName("h2")
        nm.setAlignment(Qt.AlignCenter)
        cl.addWidget(nm)
        sub = QLabel(core.APP_SUBTITLE)
        sub.setObjectName("muted")
        sub.setAlignment(Qt.AlignCenter)
        cl.addWidget(sub)
        ver = QLabel(f"版本 {APP_VERSION} · PySide6 界面")
        ver.setObjectName("muted")
        ver.setAlignment(Qt.AlignCenter)
        cl.addWidget(ver)
        # V4.15：字体来源如实说明。MiSans 许可要求「在软件中特别注明使用了 MiSans」；
        # 本程序只在用户本机已安装该字体时启用，不随安装包分发字体文件。
        try:
            import qt_theme as _th
            _fi = _th.font_info()
            _note = (f"界面字体：{_fi['ui']}（系统已安装字体，未随安装包分发）"
                     f" · 等宽：{_fi['mono']}")
            if str(_fi["ui"]).startswith("MiSans"):
                _note += "　—　依《MiSans 字体知识产权许可协议》在此注明使用"
        except Exception:
            _note = "界面字体：系统默认"
        fl = QLabel(_note)
        fl.setObjectName("tiny")
        fl.setAlignment(Qt.AlignCenter)
        fl.setWordWrap(True)
        cl.addWidget(fl)
        cr = QLabel("© 2026 小囧同学 · 局域网文件与消息传输")
        cr.setObjectName("tiny")
        cr.setAlignment(Qt.AlignCenter)
        cl.addWidget(cr)
        row = QHBoxLayout()
        row.addStretch(1)
        bl = button("更新日志", "default", icon="history", fixed_width=110)
        bl.clicked.connect(self.win.open_changelog)
        bc = button("复制版本信息", "ghost", fixed_width=120)
        bc.clicked.connect(self._copy_version)
        row.addWidget(bl)
        row.addWidget(bc)
        row.addStretch(1)
        cl.addLayout(row)
        # V4.8.3：GitHub 更新
        c2, cl2 = card("软件更新", "从 GitHub Releases 获取新版本；仅检测与下载官方安装包，不携带用户数据")
        l.addWidget(c2)
        r = SettingRow("自动检查更新", "启动后静默检查一次；失败不打扰")
        self.upd_sw = Switch(bool(self.be.cfg.get("auto_update_check", True)))
        self.upd_sw.toggled.connect(self._toggle_update)
        r.add(self.upd_sw)
        cl2.addWidget(r)
        r = SettingRow("当前状态", "")
        self.upd_state = QLabel(f"当前 {APP_VERSION}")
        self.upd_state.setObjectName("muted")
        r.add(self.upd_state)
        ub = button("检查更新", "primary", icon="refresh", fixed_width=110)
        ub.clicked.connect(lambda: self.be.updater.check_async(manual=True))
        r.add(ub)
        cl2.addWidget(r)
        l.addStretch(1)
        self._render_about_logo()

    def _toggle_update(self, on: bool):
        self.be.cfg["auto_update_check"] = on
        save_config(self.be.cfg)

    def update_update_state(self):
        u = self.be.updater
        if u.state == "checking":
            self.upd_state.setText("正在检查…")
        elif u.state == "downloading":
            self.upd_state.setText(f"下载中 {int(u.progress * 100)}%")
        elif u.state == "ready":
            self.upd_state.setText(f"{u.latest.get('version', '')} 已下载校验完成，待更新重启")
        elif u.state == "available":
            self.upd_state.setText(f"发现新版本 {u.latest.get('version', '')}")
        else:
            self.upd_state.setText(f"当前 {APP_VERSION}")

    def _copy_version(self):
        from PySide6.QtGui import QGuiApplication
        QGuiApplication.clipboard().setText(f"{APP_NAME} {APP_VERSION} (PySide6) · © 2026 小囧同学")
        self.win.toast("版本信息已复制")

    def _render_about_logo(self):
        pm = app_logo_pixmap(72, self.devicePixelRatioF())
        self._logo_lbl.setPixmap(pm)
