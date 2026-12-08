# -*- coding: utf-8 -*-
"""设备发现：UDP 广播、心跳、在线表。"""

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

class DiscoveryService:
    def __init__(self, device_id: str, host_name: str, http_port: int,
                 mode: str = POLICY_OPEN):
        self.device_id = device_id
        self.host_name = host_name
        self.http_port = http_port
        self.mode = mode if mode in POLICY_MODES else POLICY_OPEN
        self.peers = {}          # key = device_id 或 manual:<ip>
        self._lock = threading.Lock()
        self._running = True
        self._profile: dict = {}
        self.listen_error = ""
        self.broadcast_error = ""
        self.broadcast_generation = 0
        self._announce_now = threading.Event()
        self._refresh_interfaces = threading.Event()
        self.interfaces = ()
        self.interface_error = ""
        self.listen_ready = False
        self.reply_peers = {}
        self.announcements_received = 0
        self.include_virtual = False
        # V4.9.5：UDP 风暴熔断——按源 IP 限流，超限熔断 10 秒；成员表上限
        self._udp_rate = {}      # ip -> [window_start, count]
        self._udp_blocked = {}   # ip -> block_until (monotonic)
        self.udp_dropped = 0

    def update_policy(self, mode: str):
        self.mode = mode if mode in POLICY_MODES else POLICY_OPEN

    def set_profile(self, profile: dict):
        """同步自身头像资料（仅白名单 avatar_id / eye_color_id / profile_revision）。"""
        self._profile = profile or {}

    def payload(self) -> bytes:
        data = {
            "type": "announce",
            "id": self.device_id,
            "name": self.host_name,
            "port": self.http_port,
            "version": APP_VERSION,
            # V4.8.3：设备平台（windows/macos）；旧版报文无该字段，解析侧回退「未知平台」
            "platform": APP_PLATFORM,
            "group_chat": 1,
            "mode": self.mode,
            # 旧字段兼容位（V4.0.x 解析），仅作读取辅助
            "locked": False,
            "ask": self.mode == POLICY_ASK,
            # 头像资料白名单字段；不含图片、路径或凭据
            "avatar_id": self._profile.get("avatar_id", ""),
            "eye_color_id": self._profile.get("eye_color_id", ""),
            "avatar_bg": str(self._profile.get("avatar_bg", "") or "")[:24],   # V4.9.9.1
            "profile_revision": int(self._profile.get("profile_revision", 0) or 0),
            # 本机密钥指纹（16 位，不含密钥本体）；旧版 V4.0/V4.1 不携带该字段
            "fp": device_fingerprint(),
        }
        return json.dumps(data, ensure_ascii=False).encode("utf-8")

    def _peer_from_message(self, msg: dict, addr: tuple):
        """解析发现报文为成员卡片；本机回环 / 自身报文返回 None。

        TOFU 优先使用报文携带的真实密钥指纹 fp；不发 fp 的 V4.0/V4.1 旧版
        回退 ID 派生指纹并标记 fp_legacy。
        """
        pid = str(msg.get("id", ""))
        if pid and pid == self.device_id:
            return None
        if not pid and addr[0] in set(get_local_ips()):
            return None
        # V4.8.2：端口字段先做类型/范围校验，畸形报文（如 port:"abc"）直接丢弃而不是抛异常刷日志
        try:
            port = int(msg.get("port", HTTP_BASE_PORT))
        except (TypeError, ValueError):
            return None
        if not 1 <= port <= 65535 or len(pid) > 128:
            return None
        key = (pid, addr[0], port) if pid else f"manual:{addr[0]}"
        peer = {
            "id": pid or key,
            "name": str(msg.get("name", "未知设备")),
            "ip": addr[0],
            "port": port,
            "group_chat": msg.get("group_chat") == 1,
            "mode": str(msg.get("mode")
                        or (POLICY_ASK if msg.get("ask") else POLICY_OPEN)),
            "locked": False,
            "ask": bool(msg.get("ask", False)),
            "avatar_id": str(msg.get("avatar_id", "") or ""),
            "eye_color_id": str(msg.get("eye_color_id", "") or ""),
            "avatar_bg": str(msg.get("avatar_bg", "") or "")[:24],   # V4.9.9.1
            "profile_revision": _safe_int(msg.get("profile_revision", 0)),
            # V4.6.8（E）：对方助手版本；V4.0/V4.1 旧版报文不带该字段
            "version": str(msg.get("version", "") or ""),
            # V4.8.3：对方设备平台；旧版不带 → 空串（UI 显示「未知平台」）
            "platform": str(msg.get("platform", "") or "")[:16],
            "fp": "",
            "fp_legacy": False,
            "isolated": False,
            "last": time.time(),
            "manual": False,
        }
        try:
            raw_fp = str(msg.get("fp", "") or "")
            if raw_fp:
                peer["fp"] = raw_fp
                peer["fp_legacy"] = False
                tofu_fp = raw_fp
            else:
                tofu_fp = hashlib.sha256(str(pid or key).encode("utf-8")).hexdigest()[:16]
                peer["fp"] = tofu_fp
                peer["fp_legacy"] = True
            _ok, _status = verify_peer_key(str(pid or key), tofu_fp)
            peer["tofu"] = _status
            peer["isolated"] = (_status == "rotated")
        except Exception:
            peer["tofu"] = "unknown"
        peer["key"] = key
        return peer

    def _listen_loop(self):
        """UDP 发现监听（V4.6.7 稳定性加固）。

        - bind 失败或运行中 socket 异常后不再退出线程，改为指数退避自动重连
          （1→2→4→8→8…秒），网络抖动 / 休眠唤醒 / 网卡切换后可自行恢复。
        - 单条报文解析异常只丢弃该报文，不影响监听。
        """
        backoff = 1.0
        while self._running:
            sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            if IS_WINDOWS and hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
                try:
                    sock.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
                except OSError:
                    pass
            try:
                sock.bind(("", DISCOVERY_PORT))
                self.listen_error = ""
                self.listen_ready = True
                backoff = 1.0
                network_tools.log.info("UDP listen OK port=%s", DISCOVERY_PORT)
            except OSError as error:
                self.listen_error = str(error)
                self.listen_ready = False
                network_tools.log.error("UDP bind failed port=%s error=%s", DISCOVERY_PORT, error)
                sock.close()
                if not self._running:
                    return
                self._refresh_interfaces.wait(backoff)
                backoff = min(backoff * 2, 8.0)
                continue
            sock.settimeout(1.0)
            try:
                self._listen_serve(sock)
            finally:
                self.listen_ready = False
                try:
                    sock.close()
                except OSError:
                    pass
            if not self._running:
                return
            # socket 异常退出：退避后重建 socket 继续监听
            self._refresh_interfaces.wait(backoff)
            backoff = min(backoff * 2, 8.0)

    def _listen_serve(self, sock):
        while self._running:
            try:
                data, addr = sock.recvfrom(4096)
            except socket.timeout:
                continue
            except OSError as error:
                self.listen_error = str(error)
                network_tools.log.warning("UDP recv error, will rebind: %s", error)
                return
            # V4.9.5：按源 IP 限流（2 秒窗 30 包），超限熔断 10 秒，
            # 防止伪造报文轰炸触发 TOFU 磁盘读写与成员表无界增长
            now_m = time.monotonic()
            src_ip = addr[0]
            blocked_until = self._udp_blocked.get(src_ip, 0)
            if now_m < blocked_until:
                self.udp_dropped += 1
                continue
            win = self._udp_rate.get(src_ip)
            if win is None or now_m - win[0] > 2.0:
                self._udp_rate[src_ip] = [now_m, 1]
            else:
                win[1] += 1
                if win[1] > 30:
                    self._udp_blocked[src_ip] = now_m + 10.0
                    self.udp_dropped += 1
                    network_tools.log.warning(
                        "UDP storm from %s: blocked 10s", src_ip)
                    continue
            if len(self._udp_rate) > 4096:
                # V4.9.6：只淘汰过期窗口，不再 clear() 一刀切——
                # 旧实现连 _udp_blocked 一起清空，熔断中的攻击源立即复活，
                # 攻击者轮换伪造源 IP 即可周期性重置所有限流
                for ip, win in list(self._udp_rate.items()):
                    if now_m - win[0] > 2.0:
                        self._udp_rate.pop(ip, None)
                for ip, until in list(self._udp_blocked.items()):
                    if now_m >= until:
                        self._udp_blocked.pop(ip, None)
            try:
                msg = json.loads(data.decode("utf-8"))
                if msg.get("type") != "announce":
                    continue
                peer = self._peer_from_message(msg, addr)
                if peer is None:
                    continue
                key = peer["key"]
                with self._lock:
                    old = self.peers.get(key, {})
                    peer["manual"] = old.get("manual", False)
                    # V4.9.5：成员表上限 512，超限淘汰最旧的非手动成员
                    if not old and len(self.peers) >= 512:
                        evictable = [k for k, v in self.peers.items()
                                     if not v.get("manual")]
                        if evictable:
                            oldest = min(evictable,
                                         key=lambda k: self.peers[k].get("last", 0))
                            self.peers.pop(oldest, None)
                        else:
                            continue
                    self.peers[key] = peer
                self.announcements_received += 1
                if not old:
                    network_tools.log.info("UDP new endpoint %s:%s", peer["ip"], peer["port"])
                previous = self.reply_peers.get(key, 0)
                now = time.monotonic()
                if not msg.get("reply") and (not old or msg.get("probe")) and now - previous >= 2:
                    self.reply_peers[key] = now
                    try:
                        answer = json.loads(self.payload())
                        answer["reply"] = True
                        sock.sendto(json.dumps(answer).encode("utf-8"), (addr[0], DISCOVERY_PORT))
                    except OSError as error:
                        network_tools.log.warning("UDP reply failed: %s", error)
            except Exception as error:
                network_tools.log.warning("UDP packet dropped: %s", error)

    def _broadcast_loop(self):
        """UDP 广播循环（V4.6.7 加固）：单轮任何意外异常只记录并继续，线程永不退出。"""
        state = {"next_enumeration": 0, "targets": ()}
        while self._running:
            try:
                self._broadcast_round(state)
            except Exception as error:
                network_tools.log.warning("broadcast round failed: %s", error, exc_info=True)
            try:
                self._announce_now.wait(HEARTBEAT_INTERVAL)
                self._announce_now.clear()
            except Exception:
                pass

    def _broadcast_round(self, state):
        requested = self._refresh_interfaces.is_set()
        if requested or time.monotonic() >= state["next_enumeration"]:
            self._refresh_interfaces.clear()
            try:
                cards = tuple(network_tools.query_interfaces(self.include_virtual))
                if cards != self.interfaces or requested:
                    for card in cards:
                        network_tools.log.info("interface %s: %s/%s broadcast=%s profile=%s",
                                               card.get("Index"), card["IP"], card["Prefix"],
                                               card["Broadcast"], card.get("Profile"))
                self.interfaces = cards
                self.interface_error = ""
            except (OSError, ValueError, subprocess.SubprocessError) as error:
                self.interface_error = str(error)
                network_tools.log.warning("interface enumeration: %s", error)
            state["targets"] = tuple((card["IP"], card["Broadcast"]) for card in self.interfaces)
            state["next_enumeration"] = time.monotonic() + 20
        targets = state["targets"]
        if not targets and self.interface_error:
            targets = tuple((ip, BROADCAST_ADDR) for ip in get_local_ips())
        data = json.loads(self.payload())
        if requested:
            data["probe"] = True
        payload = json.dumps(data, ensure_ascii=False).encode("utf-8")
        sent = False
        errors = []
        for address, broadcast in targets:
            try:
                with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
                    sock.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
                    sock.bind((address, 0))
                    sock.sendto(payload, (broadcast, DISCOVERY_PORT))
                sent = True
                if requested or not self.broadcast_generation:
                    network_tools.log.info("UDP send OK %s -> %s:%s", address, broadcast, DISCOVERY_PORT)
            except OSError as error:
                errors.append(str(error))
        self.broadcast_error = "" if sent else (errors[-1] if errors else "无可用 IPv4 广播接口")
        if self.broadcast_error:
            network_tools.log.warning("UDP send failed: %s", self.broadcast_error)
        self.broadcast_generation += 1

    def refresh_now(self):
        self._refresh_interfaces.set()
        self._announce_now.set()

    def add_manual(self, ip: str, port: int):
        key = f"manual:{ip}"
        pid, name, fp = key, "手动直连", ""
        mode, group_chat, version = POLICY_OPEN, False, ""
        try:
            status, res = http_post_json(ip, port, "/api/whoami", {}, timeout=2)
            if status == 200 and res.get("ok"):
                d = res.get("data", {})
                pid = str(d.get("id") or key)
                name = str(d.get("name") or name)
                fp = str(d.get("fp") or "")
                # V4.9.5：补齐策略/群聊/版本字段，手动直连不再退化为开放模式
                m = str(d.get("mode") or "")
                if m in POLICY_MODES:
                    mode = m
                group_chat = d.get("group_chat") == 1
                version = str(d.get("version") or "")
        except Exception:
            pass
        with self._lock:
            self.peers[key] = {
                "id": pid, "name": name, "ip": ip, "port": port,
                "locked": False, "ask": mode == POLICY_ASK, "last": time.time(),
                "manual": True, "version": version, "fp": fp,
                "mode": mode, "group_chat": group_chat,
            }

    def start(self):
        self._running = True
        self._threads = [threading.Thread(target=worker, daemon=True)
                         for worker in (self._listen_loop, self._broadcast_loop)]
        for thread in self._threads:
            thread.start()

    def stop(self):
        self._running = False
        # 同时唤醒两个等待点，避免重连退避期间退出最多卡 8 秒
        self._announce_now.set()
        self._refresh_interfaces.set()

    def join(self, timeout: float = 3.0) -> bool:
        """等待发现线程退出（V4.6.7）：返回是否全部退出，供退出流程释放端口。"""
        ok = True
        for thread in getattr(self, "_threads", ()):
            if thread is threading.current_thread():
                continue
            thread.join(timeout=timeout)
            if thread.is_alive():
                ok = False
        return ok

    def restart(self):
        self.stop()
        for thread in getattr(self, "_threads", ()):
            thread.join(timeout=8)
            if thread.is_alive():
                raise RuntimeError("发现线程尚未释放，暂未重新绑定")
        self._refresh_interfaces.set()
        self.start()

    def snapshot(self) -> list:
        now = time.time()
        with self._lock:
            dead = [k for k, p in self.peers.items()
                    if now - p["last"] > PEER_TIMEOUT and not p.get("manual")]
            for k in dead:
                self.peers.pop(k, None)
                self.reply_peers.pop(k, None)
            return [dict(p) for p in self.peers.values()]

    def snapshot_groups(self) -> list:
        """按稳定身份归并设备端点，隐藏同 IP 的手工地址别名。"""
        peers = self.snapshot()
        groups: dict[str, list] = {}
        for p in peers:
            groups.setdefault(p["id"], []).append(p)
        announced_ips = {p["ip"] for p in peers if not p["id"].startswith("manual:")}
        result = []
        for endpoints in groups.values():
            rep = max(endpoints, key=lambda peer: peer["last"])
            if rep["id"].startswith("manual:") and rep["ip"] in announced_ips:
                continue
            eps = endpoints
            online = any(time.time() - e.get("last", 0) <= PEER_TIMEOUT for e in eps)
            result.append({
                # 主键取代表端点 ID（兼容既有按身份增量渲染）；group_id 记录合并组
                "id": rep["id"],
                "group_id": rep["id"],
                "ip": rep["ip"],
                "name": rep.get("name", "未知设备"),
                "port": rep.get("port", HTTP_BASE_PORT),
                "mode": rep.get("mode", POLICY_OPEN),
                "locked": False,
                "ask": bool(rep.get("ask", False)),
                "avatar_id": rep.get("avatar_id", ""),
                "eye_color_id": rep.get("eye_color_id", ""),
                "profile_revision": rep.get("profile_revision", 0),
                "last": rep.get("last", 0),
                "online": online,
                "manual": any(e.get("manual", False) for e in eps),
                "endpoints": [dict(e) for e in eps],
                "endpoint_count": len(eps),
            })
        result.sort(key=lambda g: (not g["online"], g["name"], g["ip"]))
        return result

    def get_group(self, group_id: str):
        for g in self.snapshot_groups():
            if g["group_id"] == group_id or g["id"] == group_id:
                return g
        return None

    def resolve_target(self, target_id: str):
        """发送任务和已有会话始终按已选设备身份解析。"""
        return self.get_peer(target_id)

    def get_peer(self, pid: str):
        candidates = [peer for peer in self.snapshot() if peer["id"] == pid]
        return max(candidates, key=lambda peer: peer["last"], default=None)

__all__ = [k for k in list(globals()) if not k.startswith('__')]
