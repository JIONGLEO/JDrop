# -*- coding: utf-8 -*-
"""消息存储与发送记录。"""

import copy
import ctypes
import hashlib
import html
import http.client
import ipaddress
import json
import os
import queue
import re
import secrets
import shutil
import socket
import subprocess
import sys
import threading
import time
import urllib.parse
import uuid
from collections import deque
from ctypes import wintypes
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path


try:
    import winsound
except Exception:
    winsound = None

# ---- V4.6.7 已交付逻辑 / 资源模块（同目录，打包后位于 _MEIPASS 根） ----
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
try:
    import file_categories
    import time_service
    import single_instance
    import system_info
    import avatar_library
    import app_icon
    import system_notify
except Exception:  # pragma: no cover - 模块缺失时退化为内置最小桩，避免 import 崩溃
    file_categories = None
    time_service = None
    single_instance = None
    system_info = None
    avatar_library = None
    app_icon = None
    system_notify = None

from core.base import *  # noqa: F401,F403  基础层全量再导出

MSG_MAX_CHARS = 2000                 # Unicode 字符上限
MSG_MAX_BYTES = 8000                 # UTF-8 字节上限
MSG_RECALL_WINDOW = 120              # 消息撤回窗口 120 秒
MSG_DISPATCH_INTERVAL = 2.0          # 离线 outbox 重试间隔（独立调度线程）
MSG_QUICK_REPLIES = ["收到", "已完成", "请稍等"]
# ---- V4.6.9 B：grapheme 簇切分（Tk Text 索引按 UTF-16 码元计，星体 emoji = 2 码元）----

from emoji_data import EMOJI_CATEGORIES, MSG_EMOJIS, SKIN_TONES, apply_skin_tone, all_emoji
# 禁止出现在消息请求中的附件/二进制字段
MSG_FORBIDDEN_FIELDS = {
    "attachment", "attachments", "file", "files", "image", "images",
    "audio", "video", "gif", "sticker", "voice", "data", "payload",
    "blob", "binary", "thumbnail", "preview",
}


def load_messages() -> dict:
    data = load_json(MESSAGES_PATH, {})
    if not isinstance(data, dict):
        data = {}
    data.setdefault("conversations", {})
    data.setdefault("outbox", [])
    data.setdefault("batches", {})
    return data


def save_messages(data: dict, path: Path | None = None):
    return save_json_atomic(path or MESSAGES_PATH, data)


class MessageManager:
    """消息持久化、离线 outbox 与独立调度线程；与文件传输 worker 隔离。"""

    def __init__(self, app, path: Path | None = None):
        self.app = app
        self.cfg = app.cfg
        self.path = path or MESSAGES_PATH  # V4.8.2：多实例（测试/多账户）可各自独立落盘
        self.store = load_messages()
        self.lock = threading.Lock()
        self._stop = threading.Event()
        threading.Thread(target=self._dispatch_loop, daemon=True).start()

    # ---------- 基础存取 ----------
    def _persist(self):
        return save_messages(self.store, self.path)

    def _conv(self, peer_id: str, peer_name: str = "") -> dict:
        convs = self.store.setdefault("conversations", {})
        conv = convs.setdefault(peer_id, {
            "peer_name": peer_name, "unread": 0, "messages": []})
        if peer_name and not conv.get("peer_name"):
            conv["peer_name"] = peer_name
        return conv

    def find_message(self, message_id: str):
        for conv in self.store.get("conversations", {}).values():
            for m in conv.get("messages", []):
                if m.get("message_id") == message_id:
                    return conv, m
        return None, None

    def unread_total(self) -> int:
        return sum(c.get("unread", 0)
                   for c in self.store.get("conversations", {}).values())

    # ---------- 入站消息 ----------
    def validate_incoming(self, body: dict):
        """返回 (ok, code, msg, normalized)。校验身份、长度、类型、附件字段。"""
        if not isinstance(body, dict):
            return False, "BAD_REQUEST", "消息结构不正确", None
        for key in MSG_FORBIDDEN_FIELDS:
            if key in body:
                return False, "BAD_REQUEST", "消息不允许携带附件字段", None

        local_id = self.cfg["device_id"]
        to_id = str(body.get("to_id", ""))
        if to_id and to_id != local_id:
            return False, "BAD_REQUEST", "接收设备不匹配", None

        from_id = str(body.get("from_id", ""))
        # 规范 2.6：消息在任何接收模式下都不被策略阻断；身份仅记录，不作信任表硬拦截。
        if not from_id:
            return False, "BAD_REQUEST", "缺少发送设备标识", None

        text = body.get("text")
        if not isinstance(text, str):
            return False, "BAD_REQUEST", "消息正文必须为纯文本", None
        text = text.strip()
        if len(text) < 1:
            return False, "BAD_REQUEST", "消息内容为空", None
        if len(text) > MSG_MAX_CHARS:
            return False, "BAD_REQUEST", f"消息超过 {MSG_MAX_CHARS} 字符上限", None
        if len(text.encode("utf-8")) > MSG_MAX_BYTES:
            return False, "BAD_REQUEST", "消息超过 UTF-8 字节上限", None

        try:
            timestamp = float(body.get("ts", time.time()))
            time.localtime(timestamp)
        except (TypeError, ValueError, OverflowError, OSError):
            return False, "BAD_REQUEST", "消息时间无效", None

        normalized = {
            "message_id": str(body.get("message_id", "")),
            "from_id": from_id,
            "from_name": clamp_display_name(body.get("from_name", "同事")),
            "to_id": local_id,
            "batch_id": str(body.get("batch_id", "") or ""),
            "text": text,
            "ts": timestamp,
        }
        if not normalized["message_id"]:
            return False, "BAD_REQUEST", "缺少 message_id", None
        return True, "OK", "ok", normalized

    def add_incoming(self, body: dict):
        ok, code, msg, norm = self.validate_incoming(body)
        if not ok:
            return False, code, msg
        group = body.get("group")
        conversation = norm["from_id"]
        if group is not None:
            try:
                group_id = str(uuid.UUID(group["id"]))
                members = group["members"]
                name = group["name"]
                if not isinstance(members, list) or not 3 <= len(members) <= 64:
                    raise ValueError
                if any(not isinstance(member, str) or not 1 <= len(member) <= 128
                       for member in members):
                    raise ValueError
                if (len(set(members)) != len(members) or norm["to_id"] not in members
                        or norm["from_id"] not in members or not isinstance(name, str)
                        or not 1 <= len(name) <= 100):
                    raise ValueError
            except (AttributeError, KeyError, TypeError, ValueError):
                return False, "BAD_REQUEST", "群聊信息无效"
            conversation = f"group:{group_id}"
            group = {"id": group_id, "members": sorted(members), "name": name}
        with self.lock:
            known = self.store.get("conversations", {}).get(conversation)
            if known and known.get("group") != group:
                return False, "BAD_REQUEST", "群聊成员或名称不匹配"
            conv, existing = self.find_message(norm["message_id"])
            if existing:
                if (conv is not known or existing.get("from_id") != norm["from_id"]
                        or existing.get("text") != norm["text"]):
                    return False, "BAD_REQUEST", "消息 ID 冲突"
                # 幂等去重：重复投递不重复入库
                return True, "OK", "已存在（幂等）"
            conv = self._conv(conversation, group["name"] if group else norm["from_name"])
            if group:
                conv["group"] = group
            conv["messages"].append({
                "message_id": norm["message_id"],
                "direction": "in",
                "from_name": norm["from_name"],
                "from_id": norm["from_id"],
                "to_id": norm["to_id"],
                "batch_id": norm["batch_id"],
                "text": norm["text"],
                "ts": norm["ts"],
                "status": "delivered",
                "recalled": False,
            })
            conv["unread"] = conv.get("unread", 0) + 1
            if not self._persist():
                conv["messages"].pop()
                conv["unread"] -= 1
                if known is None:
                    self.store["conversations"].pop(conversation, None)
                return False, "BAD_REQUEST", "写入消息失败，请稍后重试"
        # 异步回送 delivered 回执（独立线程，不阻塞响应）
        self._send_receipt(norm["from_id"], norm["message_id"], "delivered")
        self.app.event_queue.put({
            "type": "message_in", "peer_id": conversation, "text": norm["text"],
            "peer_name": norm["from_name"], "message_id": norm["message_id"]})
        return True, "OK", "已接收"

    # ---------- 出站消息 ----------
    def compose_out(self, peer_ids: list, text: str, batch_id: str = "") -> str:
        text = text.strip()
        if not batch_id:
            batch_id = str(uuid.uuid4())
        now = time.time()
        with self.lock:
            previous_batch = self.store["batches"].get(batch_id)
            previous_state = dict(previous_batch["state"]) if previous_batch else {}
            appended = []
            batch = self.store.setdefault("batches", {}).setdefault(
                batch_id, {"peer_ids": list(peer_ids), "state": {}})
            for pid in peer_ids:
                mid = str(uuid.uuid4())
                existed = pid in self.store["conversations"]
                conv = self._conv(pid)
                appended.append((pid, mid, existed))
                conv["messages"].append({
                    "message_id": mid,
                    "direction": "out",
                    "from_id": self.cfg["device_id"],
                    "to_id": pid,
                    "batch_id": batch_id,
                    "text": text,
                    "ts": now,
                    "status": "sending",
                    "recalled": False,
                })
                batch["state"][pid] = "sending"
                if mid not in self.store.setdefault("outbox", []):
                    self.store["outbox"].append(mid)
            if not self._persist():
                for pid, mid, existed in reversed(appended):
                    self.store["outbox"].remove(mid)
                    if existed:
                        self.store["conversations"][pid]["messages"].pop()
                    else:
                        self.store["conversations"].pop(pid)
                if previous_batch is None:
                    self.store["batches"].pop(batch_id)
                else:
                    batch["state"] = previous_state
                raise OSError("write message history failed")
        return batch_id

    def create_group(self, members, name):
        gid = str(uuid.uuid4())
        conversation = f"group:{gid}"
        with self.lock:
            self._conv(conversation, name)["group"] = {
                "id": gid, "name": name,
                "members": sorted({self.cfg["device_id"], *members}),
            }
            self._persist()
        return conversation

    def compose_group(self, conversation, text):
        with self.lock:
            conv = self.store["conversations"][conversation]
            mid = str(uuid.uuid4())
            local = self.cfg["device_id"]
            targets = {pid: "sending" for pid in conv["group"]["members"] if pid != local}
            conv["messages"].append({
                "message_id": mid, "direction": "out", "from_id": local,
                "text": text, "ts": time.time(), "status": "sending",
                "targets": targets, "recalled": False,
            })
            self.store["outbox"].append(mid)
            if not self._persist():
                self.store["outbox"].pop()
                conv["messages"].pop()
                raise OSError("write group message history failed")

    def _deliver_group(self, conversation, message):
        mid = message["message_id"]
        for pid, state in list(message["targets"].items()):
            if state not in ("sending", "offline"):
                continue
            peer = self.app.discovery.resolve_target(pid)
            state = "offline"
            if peer and peer.get("group_chat"):
                payload = {
                    "message_id": mid, "from_id": self.cfg["device_id"],
                    "from_name": self.app.host_name, "to_id": pid,
                    "text": message["text"], "ts": message["ts"],
                    "group": conversation["group"],
                }
                try:
                    status, result = http_post_json(
                        peer["ip"], peer["port"], "/api/message", payload, timeout=3)
                    state = "delivered" if status == 200 and result.get("ok") else "failed"
                except (OSError, ValueError, http.client.HTTPException):
                    state = "failed"
            elif peer:
                state = "unsupported"
            with self.lock:
                if message["targets"][pid] == "read" or message["targets"][pid] == state:
                    continue
                message["targets"][pid] = state
                self._persist()
            self.app.event_queue.put({"type": "message_status", "message_id": mid})
        with self.lock:
            if (mid in self.store["outbox"] and not
                    any(state in ("sending", "offline") for state in message["targets"].values())):
                self.store["outbox"].remove(mid)
                self._persist()

    def retry_group(self, message_id):
        with self.lock:
            _, message = self.find_message(message_id)
            for pid, state in message["targets"].items():
                if state in ("failed", "unsupported"):
                    message["targets"][pid] = "sending"
            if message_id not in self.store["outbox"]:
                self.store["outbox"].append(message_id)
            self._persist()

    def retry_batch(self, batch_id):
        changes = []
        with self.lock:
            batch = self.store["batches"].get(batch_id)
            if not batch:
                return False
            for pid, state in batch["state"].items():
                if state != "failed":
                    continue
                conv = self.store["conversations"].get(pid, {})
                message = next((item for item in conv.get("messages", [])
                                if item.get("batch_id") == batch_id and item.get("status") == "failed"
                                and not item.get("recalled")), None)
                if message:
                    message["status"] = "sending"
                    changes.append((pid, message))
            new_outbox = []
            for pid, message in changes:
                batch["state"][pid] = "sending"
                mid = message["message_id"]
                if mid not in self.store["outbox"]:
                    self.store["outbox"].append(mid)
                    new_outbox.append(mid)
            if not self._persist():
                for pid, message in changes:
                    batch["state"][pid] = "failed"
                    message["status"] = "failed"
                for mid in new_outbox:
                    self.store["outbox"].remove(mid)
                return False
        return bool(changes)

    def _dispatch_loop(self):
        """消息投递调度（V4.6.7 加固）：单条投递异常不影响其他消息与调度线程本身。"""
        while not self._stop.wait(MSG_DISPATCH_INTERVAL):
            try:
                self._flush_outbox()
            except Exception as error:
                network_tools.log.warning("flush outbox failed: %s", error, exc_info=True)

    def _flush_outbox(self):
        with self.lock:
            pending = list(self.store.get("outbox", []))
        for mid in pending:
            try:
                self._try_deliver(mid)
            except Exception as error:
                network_tools.log.warning("deliver %s failed: %s", mid, error, exc_info=True)

    def _try_deliver(self, message_id: str):
        conv, m = self.find_message(message_id)
        # V4.9.5：已撤回消息永不投递（双保险，recall 已移出 outbox）
        if m and m.get("recalled"):
            with self.lock:
                if message_id in self.store.get("outbox", []):
                    self.store["outbox"].remove(message_id)
                    self._persist()
            return
        if m and "targets" in m:
            self._deliver_group(conv, m)
            return
        if not m or m.get("status") not in ("sending", "failed"):
            return
        batch = self.store["batches"].get(m.get("batch_id"), {})
        if m.get("status") == "failed" and len(batch.get("peer_ids", [])) > 1:
            return
        peer = self.app.discovery.resolve_target(m["to_id"])
        if not peer:
            # V4.9.5：网页设备走统一路由（inbox / 网关中继），
            # 旧实现只查原生 discovery，对话发文字给手机永远卡 sending
            route = self.app.resolve_route(m["to_id"]) \
                if hasattr(self.app, "resolve_route") else None
            if route and route.get("kind") == "web" and route.get("online"):
                self._deliver_web(message_id, m, route)
            return  # 离线：留在 outbox，待在线重试
        payload = {
            "message_id": message_id,
            "from_id": self.cfg["device_id"],
            "from_name": self.app.host_name,
            "to_id": m["to_id"],
            "batch_id": m.get("batch_id", ""),
            "text": m["text"],
            "ts": m["ts"],
        }
        try:
            status, result = http_post_json(
                peer["ip"], peer["port"], "/api/message", payload, timeout=10)
            if status == 200 and result.get("ok"):
                self._update_status(message_id, "sent")
                self._remove_outbox(message_id)
            else:
                self._update_status(message_id, "failed")
        except Exception as error:
            network_tools.log.warning("message %s -> %s failed: %s",
                                      message_id, m["to_id"], error)
            self._update_status(message_id, "failed")

    def _deliver_web(self, message_id: str, m: dict, route: dict):
        """V4.9.5：文字消息投递到网页设备（本网关 inbox / 跨网关中继）。"""
        msg = {"message_id": message_id, "from_id": self.cfg["device_id"],
               "from_name": self.app.host_name, "text": m["text"], "ts": m["ts"]}
        ok = False
        try:
            if route.get("gateway_id") == self.cfg["device_id"]:
                ok = self.app.mobile.push_message(route["sid"], dict(msg))
            else:
                fed = getattr(self.app, "federation", None)
                gw_peer = self.app.discovery.get_peer(route["gateway_id"])
                if fed is not None and gw_peer:
                    st, res = fed._post(
                        route["gateway_id"], gw_peer, "/api/gw/message",
                        json.dumps({"target_device_id": m["to_id"],
                                    "msg": msg}).encode())
                    ok = st == 200 and bool(res.get("ok"))
        except Exception as error:
            network_tools.log.warning("web message %s -> %s failed: %s",
                                      message_id, m["to_id"], error)
        if ok:
            self._update_status(message_id, "sent")
            self._remove_outbox(message_id)
        else:
            self._update_status(message_id, "failed")

    def _update_status(self, message_id: str, status: str):
        with self.lock:
            conv, m = self.find_message(message_id)
            if not m:
                return
            if m.get("status") in ("read", "delivered") and status in ("sent", "failed"):
                return
            m["status"] = status
            bid = m.get("batch_id")
            if bid:
                batch = self.store.get("batches", {}).get(bid)
                if batch:
                    batch.setdefault("state", {})[m["to_id"]] = status
            self._persist()
        self.app.event_queue.put({
            "type": "message_status", "message_id": message_id, "status": status})

    def _remove_outbox(self, message_id: str):
        with self.lock:
            if message_id in self.store.get("outbox", []):
                self.store["outbox"].remove(message_id)
                self._persist()

    def apply_receipt(self, message_id: str, from_id: str, status: str):
        with self.lock:
            conv, m = self.find_message(message_id)
            if not m:
                return False, "BAD_REQUEST", "回执对应的消息不存在"
            if m.get("to_id") != from_id and from_id not in m.get("targets", {}):
                return False, "UNTRUSTED", "回执设备与消息接收方不匹配"
            if status not in ("delivered", "read"):
                return False, "BAD_REQUEST", "回执状态非法"
            if m.get("kind") == "file" and m.get("direction") == "out":
                # V4.9.4：文件消息的 status 承载传输状态，已读回执单独存 receipt，互不覆盖
                if m.get("receipt") != "read":
                    m["receipt"] = status
            elif "targets" in m:
                if m["targets"][from_id] != "read":
                    m["targets"][from_id] = status
            elif m.get("status") != "read":
                m["status"] = status
            bid = m.get("batch_id")
            if bid:
                batch = self.store.get("batches", {}).get(bid)
                if batch:
                    batch.setdefault("state", {})[from_id] = status
            self._persist()
        self.app.event_queue.put({
            "type": "message_status", "message_id": message_id, "status": status})
        return True, "OK", "回执已更新"

    def recall(self, message_id: str, from_id: str):
        """撤回本人发送的消息。本地标记 + 推送对方同步撤回（V4.8.2 补齐双向同步）。
        返回 (ok, code, msg)；msg 中附带对方是否在线的信息供 UI 提示。

        V4.9.5：
        - 撤回即移出 outbox 并置终态——离线撤回的消息不再在对方上线后照常投递；
        - 群消息（targets 字典）按成员逐一推送撤回（旧实现 targets={None:mid} 直接落空）；
        - _send_recall 改同步短超时，"已同步"计数反映真实 POST 结果。"""
        with self.lock:
            conv, m = self.find_message(message_id)
            if not m:
                return False, "BAD_REQUEST", "消息不存在"
            if m.get("from_id") != from_id:
                return False, "UNTRUSTED", "只能撤回本人发送的消息"
            if time.time() - float(m.get("ts", 0)) > MSG_RECALL_WINDOW:
                return False, "HASH_RECALL_WINDOW", "撤回超时（超过 2 分钟）"
            m["recalled"] = True
            targets: dict = {}
            if "targets" in m:
                # 群消息：所有成员共用同一 message_id
                for pid in m["targets"]:
                    m["targets"][pid] = "recalled"
                    targets[pid] = message_id
            else:
                m["status"] = "recalled"
                if m.get("to_id"):
                    targets[m["to_id"]] = message_id
            # 群发 batch：其它目标会话里的副本一并标记并收集各自 message_id
            batch = m.get("batch_id")
            if batch:
                for c in self.store.get("conversations", {}).values():
                    for x in c.get("messages", []):
                        if x.get("batch_id") == batch and x.get("from_id") == from_id:
                            x["recalled"] = True
                            x["status"] = "recalled"
                            if x.get("to_id"):
                                targets[x["to_id"]] = x.get("message_id")
            # 移出 outbox，终止一切后续投递
            for mid_ in {message_id, *targets.values()}:
                if mid_ in self.store.get("outbox", []):
                    self.store["outbox"].remove(mid_)
            self._persist()
        self.app.event_queue.put({
            "type": "message_recalled", "message_id": message_id})
        # 通知各接收端同步撤回（各自 message_id）；离线目标静默跳过
        delivered = 0
        for pid, mid_ in targets.items():
            if self._send_recall(pid, mid_, from_id):
                delivered += 1
        if not targets:
            return True, "OK", "已撤回"
        if delivered == 0:
            return True, "OK_OFFLINE", "已撤回（对方不在线，消息不会再投递）"
        if delivered < len(targets):
            return True, "OK_PARTIAL", f"已撤回（{delivered}/{len(targets)} 位已同步）"
        return True, "OK", "已撤回"

    def delete_message(self, message_id: str, from_id: str = "") -> bool:
        """V4.9.3 本地删除一条消息记录（仅本机，不同步对端，不删文件）。"""
        with self.lock:
            for c in self.store.get("conversations", {}).values():
                msgs = c.get("messages", [])
                for i, m in enumerate(msgs):
                    if m.get("message_id") == message_id:
                        msgs.pop(i)
                        self._persist()
                        return True
        return False

    def delete_messages(self, ids) -> int:
        ids = set(ids)
        with self.lock:
            n = 0
            for c in self.store.get("conversations", {}).values():
                msgs = c.get("messages", [])
                keep = [m for m in msgs if m.get("message_id") not in ids]
                n += len(msgs) - len(keep)
                c["messages"] = keep
            if n:
                self._persist()
        return n

    def _send_recall(self, peer_id: str, message_id: str, from_id: str) -> bool:
        """向对端推送消息撤回。V4.9.5：同步短超时，返回真实 POST 结果
        （旧实现异步发射即返回 True，"已同步"提示是假的）。"""
        peer = self.app.discovery.get_peer(peer_id) if self.app.discovery else None
        if not peer:
            return False
        try:
            status, result = http_post_json(
                peer["ip"], peer["port"], "/api/message/recall",
                {"message_id": message_id, "from_id": from_id}, timeout=3)
            return status == 200 and bool(result.get("ok"))
        except Exception as error:
            network_tools.log.warning("recall %s -> %s failed: %s",
                                      message_id, peer.get("ip"), error)
            return False

    def mark_read(self, peer_id: str):
        # V4.9.8：落盘与回执移出锁——旧实现持锁内全量 JSON 写盘，
        # 多会话未读时切入消息页签是 UI 线程连续多次全局停顿
        receipts = []
        with self.lock:
            conv = self.store.get("conversations", {}).get(peer_id)
            if not conv:
                return
            conv["unread"] = 0
            # 向对方回送已读回执（逐条）
            for m in conv.get("messages", []):
                # V4.9.5：文件消息不参与已读改写——接收中文件被标 read 会让
                # 气泡提前显示"完成"，且 received 事件按状态回填路径永远落空
                if m.get("kind") == "file":
                    continue
                if m.get("direction") == "in" and m.get("status") != "read":
                    m["status"] = "read"
                    if m.get("from_id"):   # V4.9.3 自查：缺 from_id 的旧/损坏消息不再让打开会话崩溃
                        receipts.append((m["from_id"], m["message_id"]))
        for from_id, message_id in receipts:
            self._send_receipt(from_id, message_id, "read")
        self._persist()

    def clear_conversation(self, peer_id: str):
        with self.lock:
            self.store.get("conversations", {}).pop(peer_id, None)
            self._persist()

    def clear_all(self):
        with self.lock:
            self.store["conversations"] = {}
            self.store["outbox"] = []
            self.store["batches"] = {}
            self._persist()

    def _send_receipt(self, peer_id: str, message_id: str, status: str):
        peer = self.app.discovery.get_peer(peer_id)
        if not peer:
            return

        def worker():
            try:
                http_post_json(peer["ip"], peer["port"], "/api/message/receipt",
                               {"message_id": message_id, "from_id": self.cfg["device_id"],
                                "status": status}, timeout=10)
            except Exception as error:
                network_tools.log.warning("receipt %s -> %s failed: %s",
                                          message_id, peer.get("ip"), error)
        threading.Thread(target=worker, daemon=True).start()

__all__ = [k for k in list(globals()) if not k.startswith('__')]
