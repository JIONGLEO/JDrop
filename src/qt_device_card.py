# -*- coding: utf-8 -*-
"""qt_device_card —— V4.15 统一设备卡片与设备视图模型。

设计目标：同一台设备在「发送首页 / 设备管理 / 手机互传弹窗」三处显示完全
一致的字段、状态口径与交互语义，不再各写一套。

视图模型（normalize_*）只做数据整形，不改协议与身份逻辑：
- 去重一律以 **长期设备身份 device_id** 为准（绝不按名称或 IP 合并）；
  同身份多会话取最近活跃者为代表，并保留 merged_sessions 计数供 UI 提示。
- 在线口径统一：
  · 电脑（native）：以 discovery 端点心跳新鲜度（PEER_TIMEOUT）判定，
    手工添加但长期无心跳的条目不再被当成在线（此前恒在线，导致离线设备
    混入首页可选接收目标）。
  · 手机（web）：沿用 mobile_web 会话 last_seen < 120s 的真实口径。
- 授权状态来自 device_registry（revoked）；「待领取 N」是会话 outbox 队列
  的真实长度，不再谎称"已推送总数"；历史累计推送数无真实数据源，UI 不显示。
署名：小囧同学
"""
from __future__ import annotations

import time

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QFrame, QHBoxLayout, QVBoxLayout, QLabel

from qt_widgets import Avatar, chip, button, fmt_time, FlowLayout

WEB_ONLINE_S = 120   # 与 mobile_web.snapshot 的在线阈值一致


def _peer_timeout() -> float:
    try:
        import lan_core as core
        return float(getattr(core, "PEER_TIMEOUT", 10.0))
    except Exception:
        return 10.0


# ---------------------------------------------------------------------------
# 视图模型
# ---------------------------------------------------------------------------
def normalize_native(be, peers: list) -> list:
    """discovery 端点 → 统一设备列表（同 id 多端点取最新心跳）。"""
    now = time.time()
    fresh_s = _peer_timeout()
    best: dict = {}
    for p in peers:
        pid = p.get("id") or ""
        if not pid or pid == be.cfg.get("device_id"):
            continue
        last = float(p.get("last", 0) or 0)
        if pid not in best or last > float(best[pid].get("_last", 0)):
            best[pid] = p
            best[pid]["_last"] = last
    out = []
    for pid, p in best.items():
        last = float(p.get("_last", 0) or 0)
        out.append({
            "identity": pid, "sid": "", "kind": "native",
            "name": be.peer_display({"ip": p.get("ip", ""), "id": pid,
                                     "name": p.get("name", "")}),
            "platform": p.get("platform", "") or "桌面端",
            "version": p.get("version", ""),
            "ip": p.get("ip", ""), "port": int(p.get("port", 0) or 0),
            "online": (now - last) <= fresh_s,
            "last_seen": last, "created": 0.0,
            "manual": pid.startswith("manual:"),
            "transferring": False, "pending": 0,
            "merged_sessions": 0, "revoked": False, "authorized": True,
            "avatar_id": p.get("avatar_id", ""),
            "eye_color_id": p.get("eye_color_id", ""),
            "avatar_bg": p.get("avatar_bg", ""),
        })
    out.sort(key=lambda d: (not d["online"], -d["last_seen"], d["name"]))
    return out


def normalize_web(be, sessions: list, registry=None) -> list:
    """mobile 会话 → 按长期身份 device_id 归并（无身份的历史会话按 sid 独立）。"""
    now = time.time()
    reg = registry if registry is not None else getattr(getattr(be, "mobile", None),
                                                        "registry", None)
    groups: dict = {}
    for s in sessions or []:
        key = s.get("device_id") or f"sid:{s.get('id', '')}"
        groups.setdefault(key, []).append(s)
    out = []
    for ident, grp in groups.items():
        grp.sort(key=lambda x: float(x.get("last_seen", 0) or 0), reverse=True)
        s = grp[0]
        try:
            rec = (reg.get(ident) if reg is not None else None) or {}
        except Exception:
            rec = {}
        online = bool(s.get("online")) or \
            (now - float(s.get("last_seen", 0) or 0)) < WEB_ONLINE_S
        pending = 0
        for x in grp:
            if isinstance(x.get("outbox"), list):
                pending += len(x["outbox"])
            else:
                pending += int(x.get("outbox_count", 0) or 0)
        out.append({
            "identity": ident, "sid": s.get("id", ""), "kind": "web",
            "name": be.peer_display({"ip": s.get("ip", ""), "id": ident,
                                     "name": s.get("name", "")}),
            "platform": s.get("platform", "") or "网页设备",
            "version": "", "ip": s.get("ip", ""), "port": 0,
            "online": online,
            "last_seen": float(s.get("last_seen", 0) or 0),
            "created": float(s.get("created", 0) or 0),
            "manual": False,
            "transferring": any(x.get("transferring") for x in grp),
            "pending": pending,
            "merged_sessions": len(grp) - 1,
            "sids": [x.get("id", "") for x in grp if x.get("id")],
            "revoked": bool(rec.get("revoked")),
            "authorized": bool(rec) and not bool(rec.get("revoked")),
            "avatar_id": rec.get("avatar_id", ""),
            "eye_color_id": rec.get("eye_color_id", ""),
            "avatar_bg": rec.get("avatar_bg", ""),
        })
    out.sort(key=lambda d: (not d["online"], -d["last_seen"], d["name"]))
    return out


def devices_of(be, include_offline_web: bool = False) -> tuple[list, list]:
    """(电脑设备, 手机设备)。手机默认只返回在线且未撤销授权（可接收）。"""
    native = normalize_native(be, be.discovery.snapshot())
    try:
        sess = be.mobile.snapshot()
    except Exception:
        sess = []
    web = normalize_web(be, sess)
    if not include_offline_web:
        web = [d for d in web if d["online"] and not d["revoked"]]
    return native, web


# ---------------------------------------------------------------------------
# 统一卡片组件
# ---------------------------------------------------------------------------
def _btn_w(text: str) -> int:
    return max(64, 30 + 15 * len(text))


class DeviceCard(QFrame):
    """统一设备卡片。

    variant：
    - ``full``    设备管理页：名称行 + 徽标行 + IP 行 + 操作行
    - ``compact`` 弹窗 / 侧栏：名称与状态同行 + 右侧动作
    - ``select``  首页可选接收目标：左侧勾选标记，整行可点

    actions 由调用方给 ``(文本, kind, 回调)``，组件只负责统一呈现。
    """

    def __init__(self, d: dict, theme: str = "light", variant: str = "full",
                 actions: list | None = None, selected: bool = False,
                 on_toggle=None, parent=None):
        super().__init__(parent)
        self.d = d
        self.theme = theme
        self.variant = variant
        self.selected = selected
        self.on_toggle = on_toggle
        self.setObjectName("devcard" if d.get("online") else "devcard_off")
        self.setMinimumWidth(300 if variant == "full" else 260)
        online = bool(d.get("online"))

        # ---- 名称 + 状态角标 ----
        name_row = FlowLayout(hspace=6, vspace=4, min_item_w=48, uniform=False)
        self.nm = QLabel(d.get("name") or "未命名设备")
        self.nm.setObjectName("dev_title")
        self.nm.setProperty("offline", "true" if not online else "false")
        name_row.addWidget(self.nm)
        name_row.addWidget(chip("电脑" if d["kind"] == "native" else "手机网页",
                                "info" if d["kind"] == "native" else "muted"))
        if d.get("manual"):
            name_row.addWidget(chip("手动", "warn"))
        if d.get("merged_sessions"):
            name_row.addWidget(chip(f"会话×{d['merged_sessions'] + 1}", "warn"))
        if d["kind"] == "web" and d.get("revoked"):
            name_row.addWidget(chip("授权已撤销", "danger"))
        if online and d.get("transferring"):
            name_row.addWidget(chip("传输中", "info"))
        if d.get("pending"):
            name_row.addWidget(chip(f"待领取 {d['pending']}", "warn"))

        # ---- 元信息（平台/版本 + 等宽地址 + 活动时间） ----
        meta_row = FlowLayout(hspace=6, vspace=4, min_item_w=48, uniform=False)
        if d.get("platform"):
            meta_row.addWidget(chip(d["platform"], "muted"))
        if d.get("version"):
            meta_row.addWidget(chip(d["version"], "info"))
        ip = d.get("ip") or "IP 未知"
        if d.get("port"):
            ip = f"{ip}:{d['port']}"
        tail = "在线" if online else ("最近 " + fmt_time(d["last_seen"])
                                    if d.get("last_seen") else "离线")
        self.ip_lbl = QLabel(f"{ip}  ·  {tail}")
        self.ip_lbl.setObjectName("dev_ip")
        self.ip_lbl.setTextInteractionFlags(Qt.TextSelectableByMouse)
        meta_row.addWidget(self.ip_lbl)

        # ---- 动作 ----
        act_row = QHBoxLayout()
        act_row.setSpacing(6)
        for item in (actions or []):
            text, kind, cb = item[0], item[1], item[2]
            enabled = item[3] if len(item) > 3 else True
            b = button(text, kind, fixed_width=_btn_w(text))
            b.clicked.connect(cb)
            b.setEnabled(bool(enabled))
            if not enabled:
                b.setToolTip("设备当前离线，暂不可用")
            act_row.addWidget(b)
        act_row.addStretch(1)

        self.mark = None
        if variant in ("compact", "select"):
            lay = QHBoxLayout(self)
            lay.setContentsMargins(12, 8, 12, 8)
            lay.setSpacing(10)
            if variant == "select":
                self.mark = QLabel("✓" if selected else "")
                self.mark.setObjectName("dev_mark")
                self.mark.setFixedWidth(18)
                self.mark.setAlignment(Qt.AlignCenter)
                lay.addWidget(self.mark)
            self.avatar = Avatar(30, show_status=True)
            lay.addWidget(self.avatar)
            col = QVBoxLayout()
            col.setSpacing(2)
            col.addLayout(name_row)
            col.addLayout(meta_row)
            lay.addLayout(col, 1)
            lay.addLayout(act_row)
        else:
            lay = QVBoxLayout(self)
            lay.setContentsMargins(14, 12, 14, 12)
            lay.setSpacing(8)
            top = QHBoxLayout()
            top.setSpacing(10)
            self.avatar = Avatar(38, show_status=True)
            top.addWidget(self.avatar)
            col = QVBoxLayout()
            col.setSpacing(5)
            col.addLayout(name_row)
            col.addLayout(meta_row)
            top.addLayout(col, 1)
            lay.addLayout(top)
            lay.addLayout(act_row)

        self.avatar.set_peer({"id": d.get("identity", ""), "name": d.get("name", ""),
                              "avatar_id": d.get("avatar_id", ""),
                              "eye_color_id": d.get("eye_color_id", ""),
                              "avatar_bg": d.get("avatar_bg", "")},
                             theme, online=online)

    def mouseReleaseEvent(self, e):
        if self.variant == "select" and self.on_toggle and e.button() == Qt.LeftButton:
            self.on_toggle(self.d)
        super().mouseReleaseEvent(e)

    def set_selected(self, on: bool):
        self.selected = on
        if self.mark is not None:
            self.mark.setText("✓" if on else "")


def pushable_devices(be) -> list:
    """首页 / 发送目标专用：真正在线且可接收（未撤销授权）的设备。"""
    native, web = devices_of(be, include_offline_web=False)
    return [d for d in native if d["online"]] + [d for d in web if d["online"] and not d["revoked"]]
