# -*- coding: utf-8 -*-
"""gateway_link —— V4.9 跨网关控制通道与目录同步（规范 §10.3 / §10.4）。

- 网关发现沿用原生 DiscoveryService（UDP），不另起发现机制；
- 控制通道走现有 HTTP 端口 /api/gw/*，HMAC-SHA256 签名 + 时间窗 + nonce 防重放；
- 信任建立：双方桌面各一次确认（展示对端指纹），记忆后不再重复配对；
- 目录同步：全量快照 + 代次(gen)去重 + 租约过期；网关断开撤销在线路由、保留身份；
- 中继：流式分块、visited 防环（跳数≤2）、transfer_id 幂等；
- 不广播长期凭证 / 文件名 / 消息内容；HTTP 明文边界不宣称加密。

署名：小囧同学
"""
from __future__ import annotations

import hashlib
import hmac
import ipaddress
import json
import math
import secrets
import threading
import time
import urllib.parse

import lan_core as core

TRUST_PATH = core.user_data.data_dir() / "lan_drop_gw_trust.json"
LEASE = 20.0
SYNC_INTERVAL = 5.0
MAX_HOPS = 2


def _body_sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _sign(secret: str, gw_id: str, ts: str, nonce: str, method: str,
          path: str, body_sha: str) -> str:
    msg = f"{gw_id}|{ts}|{nonce}|{method}|{path}|{body_sha}"
    return hmac.new(secret.encode(), msg.encode(), hashlib.sha256).hexdigest()


class GatewayLink:
    def __init__(self, ctx):
        self.ctx = ctx
        self.lock = threading.RLock()
        self.trust: dict = core.load_json(TRUST_PATH, {})
        if not isinstance(self.trust, dict):
            self.trust = {}
        self.remote: dict = {}        # device_id -> 路由条目
        self.pending_offer: dict = {}  # gw_id -> {secret, fp, name}（待本机确认）
        self._proposed: dict = {}      # gw_id -> 本机发起的固定 secret（重试不变）
        self._nonce: dict = {}
        self._boot_ts = time.time()   # V4.9.6：nonce 表内存态，重启清空——
        # 早于启动时间 30s 窗口的签名一律拒绝，消除重启后的 30s 重放窗口
        self._recover_fail: dict = {}  # gw_id -> [失败次数, 封禁截止]（恢复码限速）
        self._trust_asked: set = set()
        self._stop = threading.Event()
        threading.Thread(target=self._loop, daemon=True).start()

    # ---------------- 信任 ----------------
    def _persist(self):
        core.save_json_atomic(TRUST_PATH, self.trust)

    def _lan_auto_trust(self) -> bool:
        """V4.10-beta4：默认开启同网段设备自动互信（无需手动授权）。"""
        return bool(self.ctx.cfg.get("lan_auto_trust", True))

    def _same_lan(self, ip: str) -> bool:
        """V4.10-beta4：判断对端 IP 是否与本机某网卡处于同一子网。
        仅同网段才自动互信；跨网关/远程仍走手动确认（保留 V4.9.5 安全加固）。

        V4.10 正式版修复：显式排除回环 / 链路本地 / 组播地址——回环网卡常被
        枚举进 interfaces，若不排除会把 127.0.0.1 误判为"同网段"而自动互信，
        既违背"局域网其他设备"的本意，也破坏 I11 信任安全不变量。"""
        try:
            addr = ipaddress.ip_address(ip)
        except ValueError:
            return False
        if addr.is_loopback or addr.is_link_local or addr.is_multicast \
                or addr.is_unspecified:
            return False
        for card in getattr(self.ctx.discovery, "interfaces", ()) or ():
            try:
                local = ipaddress.ip_address(card["IP"])
                if local.is_loopback or local.is_link_local:
                    continue
                net = ipaddress.ip_network(
                    f"{card['IP']}/{card.get('Prefix') or 24}", strict=False)
                if addr in net:
                    return True
            except (ValueError, KeyError, TypeError):
                continue
        return False

    def _auto_trust(self, gw_id: str, name: str, fp: str, secret: str) -> None:
        """V4.10-beta4：同网段自动落库信任（发起/应答两侧对称执行）。"""
        with self.lock:
            self.trust[gw_id] = {"name": name, "fp": fp, "secret": secret,
                                 "confirmed": True, "auto": True,
                                 "confirmed_at": time.time()}
            self._persist()


    def _pick_secret(self, gw_id: str, received_secret: str) -> str:
        """V4.9.5：双方互发 offer 时各自持有两个候选 secret，
        按设备 ID 字典序确定性选取同一个（小 ID 方的提议优先），
        否则两侧采纳不同 secret，签名互验永远 403。"""
        ours = self._proposed.get(gw_id, "")
        theirs = received_secret or ""
        if ours and theirs:
            return ours if self.ctx.cfg["device_id"] < gw_id else theirs
        return ours or theirs

    def trusted(self, gw_id: str) -> dict | None:
        with self.lock:
            t = self.trust.get(gw_id)
            return t if t and t.get("confirmed") else None

    def confirm_trust(self, gw_id: str) -> bool:
        """桌面确认：对待本机确认的 offer 落库；或主动发起方重试 offer。"""
        with self.lock:
            pend = self.pending_offer.pop(gw_id, None)
            if pend:
                self.trust[gw_id] = {"name": pend["name"], "fp": pend["fp"],
                                     "secret": self._pick_secret(gw_id, pend["secret"]),
                                     "confirmed": True,
                                     "confirmed_at": time.time()}
                self._persist()
                return True
        return False

    def _offer(self, peer: dict, auto: bool = False):
        with self.lock:
            secret = self._proposed.setdefault(peer["id"], secrets.token_urlsafe(32))
        payload = {"gw_id": self.ctx.cfg["device_id"], "name": self.ctx.host_name,
                   "fp": core.device_fingerprint(), "secret": secret}
        try:
            status, res = core.http_post_json(peer["ip"], peer["port"],
                                              "/api/gw/offer", payload, timeout=5)
        except Exception:
            return
        if status == 200 and res.get("ok"):
            # V4.9.5：仅当对端用户已确认（state=trusted）才落库信任。
            # 旧实现 pending 也置 confirmed=True，任何主机回 200 即可
            # 在本机零确认下成为受信网关（持有 secret 可签名调用全部接口）
            if (res.get("data") or {}).get("state") != "trusted":
                return
            with self.lock:
                pend = self.pending_offer.pop(peer["id"], None) or {}
                # V4.9.5：优先采用对端确认时落库的 secret（应答携带），
                # 杜绝双方提议未互达时选取不一致
                adopted = str((res.get("data") or {}).get("secret", "")) or \
                    self._pick_secret(peer["id"], pend.get("secret", ""))
                self.trust[peer["id"]] = {"name": peer.get("name", ""),
                                          "fp": peer.get("fp", ""),
                                          "secret": adopted,
                                          "confirmed": True,
                                          "confirmed_at": time.time()}
                self._persist()

    # ---------------- 签名校验 ----------------
    def _authed(self, handler, path: str, body: bytes) -> str | None:
        gw_id = handler.headers.get("X-GW-Id", "")
        ts = handler.headers.get("X-GW-Ts", "")
        nonce = handler.headers.get("X-GW-Nonce", "")
        sig = handler.headers.get("X-GW-Sig", "")
        t = self.trusted(gw_id)
        if not t or not ts or not nonce or not sig:
            return None
        try:
            tsf = float(ts)
            # V4.9.5：NaN 会让 abs(...) > 30 恒 False，时间窗被永久绕过
            if not math.isfinite(tsf) or abs(time.time() - tsf) > 30:
                return None
            # V4.9.6：拒绝早于本进程启动窗口的签名（nonce 表重启已清空的补偿）
            if tsf < self._boot_ts - 35:
                return None
        except ValueError:
            return None
        expect = _sign(t["secret"], gw_id, ts, nonce, handler.command, path,
                       _body_sha(body))
        if not hmac.compare_digest(expect, sig):
            return None
        # V4.9.5：nonce 检查+登记合并为一次持锁原子操作（旧实现两段锁，
        # 并行重放可同时通过检查）
        with self.lock:
            now = time.time()
            self._nonce = {k: v for k, v in self._nonce.items() if now - v < 60}
            if nonce in self._nonce:
                return None
            self._nonce[nonce] = now
        return gw_id

    def _signed_headers(self, gw_id: str, method: str, path: str, body: bytes) -> dict:
        t = self.trusted(gw_id)
        ts, nonce = str(int(time.time())), secrets.token_urlsafe(9)
        return {"X-GW-Id": self.ctx.cfg["device_id"], "X-GW-Ts": ts,
                "X-GW-Nonce": nonce,
                "X-GW-Sig": _sign(t["secret"], self.ctx.cfg["device_id"], ts,
                                  nonce, method, path, _body_sha(body)),
                "Content-Type": "application/json"}

    # ---------------- 目录 ----------------
    def local_directory(self) -> list:
        out = []
        for s in self.ctx.mobile.snapshot():
            dev = self.ctx.mobile.registry.get(s.get("device_id", "")) or {}
            if dev.get("revoked"):
                continue
            out.append({"device_id": s["device_id"], "name": s["name"],
                        "kind": "web", "gen": int(dev.get("gen", 1)),
                        "state": "online" if s["online"] else "offline",
                        "caps": ["file", "text"]})
        return out

    def remote_devices(self) -> list:
        now = time.time()
        with self.lock:
            out = []
            for d in self.remote.values():
                gw_online = any(p["id"] == d["gateway_id"]
                                for p in self.ctx.discovery.snapshot())
                online = d["state"] == "online" and d["lease"] > now and gw_online
                out.append({"id": d["device_id"], "name": d["name"], "kind": "web",
                            "online": online, "gateway_id": d["gateway_id"],
                            "gen": d["gen"], "state": d["state"]})
            return out

    def _merge(self, gw_id: str, devices: list):
        now = time.time()
        with self.lock:
            seen = set()
            for d in devices:
                did = d.get("device_id", "")
                if not did:
                    continue
                seen.add(did)
                old = self.remote.get(did)
                if old and old["gateway_id"] != gw_id and old["gen"] >= d.get("gen", 0):
                    continue        # 认证代次优先，旧路由失效
                self.remote[did] = {"device_id": did, "name": d.get("name", ""),
                                    "kind": "web", "gateway_id": gw_id,
                                    "gen": int(d.get("gen", 1)),
                                    "state": d.get("state", "online"),
                                    "lease": now + LEASE, "caps": d.get("caps", [])}
            for did, d in list(self.remote.items()):
                if d["gateway_id"] == gw_id and did not in seen:
                    d["state"] = "offline"     # 撤销在线路由，保留身份
                    d.setdefault("offline_since", now)
                # V4.9.5：离线超 7 天的远端身份驱逐，防无限残留
                if d["state"] == "offline" and \
                        now - d.get("offline_since", now) > 7 * 86400:
                    self.remote.pop(did, None)

    def _sync(self, peer: dict):
        body = json.dumps({"since": 0}).encode()
        path = "/api/gw/sync"
        try:
            import http.client
            conn = http.client.HTTPConnection(peer["ip"], peer["port"], timeout=5)
            conn.request("POST", path, body=body,
                         headers=self._signed_headers(peer["id"], "POST", path, body))
            resp = conn.getresponse()
            data = resp.read()
            conn.close()
            if resp.status != 200:
                return
            res = json.loads(data)
        except Exception:
            with self.lock:
                for d in self.remote.values():
                    if d["gateway_id"] == peer["id"]:
                        d["state"] = "offline"
                        # V4.9.6：异常路径同样记录离线时刻，7 天驱逐才能生效
                        d.setdefault("offline_since", time.time())
            return
        if res.get("ok"):
            self._merge(peer["id"], res.get("data", {}).get("devices", []))

    def _loop(self):
        while not self._stop.wait(SYNC_INTERVAL):
            try:
                for peer in self.ctx.discovery.snapshot():
                    if peer["id"] == self.ctx.cfg["device_id"]:
                        continue
                    if self.trusted(peer["id"]):
                        self._sync(peer)
                    else:
                        # V4.10-beta4：同网段设备默认互信，不弹手动授权提示
                        auto = self._lan_auto_trust() and self._same_lan(peer.get("ip", ""))
                        if not auto and peer["id"] not in self._trust_asked:
                            self._trust_asked.add(peer["id"])
                            self.ctx.event_queue.put({
                                "type": "gw_trust_request", "gw_id": peer["id"],
                                "name": peer.get("name", ""), "fp": peer.get("fp", "")})
                        self._offer(peer, auto=auto)   # 待对方确认期间持续重试，确认后落库
            except Exception as e:
                core.log_crash("gw_loop", e)

    # ---------------- 中继（网页跨网关互传） ----------------
    def relay_transfer(self, tr: dict, target: str, route: dict) -> tuple:
        gw = route["gateway_id"]
        peer = self.ctx.discovery.get_peer(gw)
        if not peer:
            return False, "目标网关离线"
        # V4.9.5：visited 逐跳累积透传（旧实现每跳重置为只含自己，
        # 防环检查永远只看到 1 跳，可形成网关间乒乓环路）
        visited = list(tr.get("visited") or [])
        me = self.ctx.cfg["device_id"]
        if me not in visited:
            visited.append(me)
        tr["visited"] = visited
        init = {"transfer_id": tr["transfer_id"], "target_device_id": target,
                "sender_id": tr["sender_id"], "visited": visited,
                "files": [{k: f.get(k, "") for k in ("name", "size", "sha256")}
                          for f in tr["files"]]}
        body = json.dumps(init).encode()
        try:
            status, res = self._post(gw, peer, "/api/gw/relay_init", body)
            if status != 200 or not res.get("ok"):
                return False, res.get("msg", "中继初始化被拒绝")
            for idx, f in enumerate(tr["files"]):
                ok, msg = self._relay_file(peer, gw, tr["transfer_id"], f, idx)
                if not ok:
                    return False, msg
            status, res = self._post(gw, peer, "/api/gw/relay_finish",
                                     json.dumps({"transfer_id": tr["transfer_id"]}).encode())
            if status != 200 or not res.get("ok"):
                return False, res.get("msg", "中继完成被拒绝")
        except Exception as e:
            return False, f"中继失败：{e}"
        return True, "跨网关中继中，等待对方领取"

    def cancel_remote(self, tr: dict, target: str, route: dict):
        """V4.9.5：跨网关取消同步——远端暂存/发件箱不再可下载。"""
        gw = route.get("gateway_id", "")
        peer = self.ctx.discovery.get_peer(gw)
        if not peer:
            return
        try:
            self._post(gw, peer, "/api/gw/transfer_cancel",
                       json.dumps({"transfer_id": tr["transfer_id"],
                                   "target": target}).encode())
        except Exception:
            pass

    def _post(self, gw: str, peer: dict, path: str, body: bytes):
        import http.client
        conn = http.client.HTTPConnection(peer["ip"], peer["port"], timeout=10)
        conn.request("POST", path, body=body,
                     headers=self._signed_headers(gw, "POST", path, body))
        resp = conn.getresponse()
        data = resp.read()
        conn.close()
        try:
            return resp.status, json.loads(data)
        except ValueError:
            return resp.status, {}

    def _relay_file(self, peer: dict, gw: str, tid: str, f: dict, idx: int = 0) -> tuple:
        import http.client
        path_src = f.get("path", "")
        size = int(f.get("size", 0))
        offset = 0
        with open(path_src, "rb") as fp:
            while offset < size:
                chunk = fp.read(4 * 1024 * 1024)
                if not chunk:
                    break
                q = (f"/api/gw/relay_chunk?transfer_id={tid}&offset={offset}"
                     f"&fi={idx}&name={urllib.parse.quote(f['name'])}")
                headers = self._signed_headers(gw, "POST", q, chunk)
                headers["Content-Type"] = "application/octet-stream"
                conn = http.client.HTTPConnection(peer["ip"], peer["port"], timeout=30)
                conn.request("POST", q, body=chunk, headers=headers)
                resp = conn.getresponse()
                data = resp.read()
                conn.close()
                if resp.status != 200:
                    return False, f"中继分块被拒绝 offset={offset}"
                offset += len(chunk)
        # V4.9.5：源文件被截断时不再谎报成功（旧实现 break 后仍返回 True）
        if offset < size:
            return False, "源文件读取不完整，中继中止"
        return True, ""

    # ---------------- HTTP 入口 ----------------
    def handle(self, handler, ctx, parsed):
        path = parsed.path
        ip = handler.client_address[0]

        def j(code, obj):
            handler._json(code, obj)

        import ipaddress
        try:
            addr = ipaddress.ip_address(ip)
            private = addr.is_private or addr.is_loopback or addr.is_link_local
        except ValueError:
            private = False
        if not private:
            j(403, {"ok": False, "msg": "仅限局域网"})
            return

        if path == "/api/gw/offer" and handler.command == "POST":
            body = handler._read_json_body() or {}
            gw_id = str(body.get("gw_id", ""))
            if not gw_id or gw_id == ctx.cfg["device_id"]:
                j(400, {"ok": False, "msg": "非法网关标识"})
                return
            ok_fp, _st = core.verify_peer_key(gw_id, str(body.get("fp", "")))
            if not ok_fp:
                j(403, {"ok": False, "msg": "指纹校验失败"})
                return
            with self.lock:
                t = self.trusted(gw_id)
                if t:
                    # V4.9.5：携带已采纳 secret，发起方直接采用，两侧必然一致
                    j(200, {"ok": True, "data": {"state": "trusted",
                                                 "secret": t["secret"]}})
                    return
                # V4.10-beta4：同网段自动互信——指纹已验证，直接采纳对端提议
                # secret 落库信任，无需本机用户手动确认（跨网段仍走 pending）
                peer_ip = handler.client_address[0]
                if self._lan_auto_trust() and self._same_lan(peer_ip):
                    sec = str(body.get("secret", "")) or secrets.token_urlsafe(32)
                    self.trust[gw_id] = {"name": str(body.get("name", "")),
                                         "fp": str(body.get("fp", "")),
                                         "secret": sec, "confirmed": True,
                                         "auto": True, "confirmed_at": time.time()}
                    self._persist()
                    j(200, {"ok": True, "data": {"state": "trusted", "secret": sec}})
                    return
                self.pending_offer[gw_id] = {"secret": str(body.get("secret", "")),
                                             "fp": str(body.get("fp", "")),
                                             "name": str(body.get("name", ""))}
            ctx.event_queue.put({"type": "gw_trust_request", "gw_id": gw_id,
                                 "name": body.get("name", ""), "fp": body.get("fp", "")})
            j(200, {"ok": True, "data": {"state": "pending"}})
            return

        # V4.9.5：鉴权前按路径限定 body 上限——旧实现无上限 read，
        # 任何私网来源一个超大 Content-Length 即可打满内存
        try:
            length = int(handler.headers.get("Content-Length", 0) or 0)
        except ValueError:
            length = -1
        max_len = 4 * 1024 * 1024 if path.startswith("/api/gw/relay_chunk") \
            else 256 * 1024
        if length < 0 or length > max_len:
            handler.close_connection = True
            j(413, {"ok": False, "msg": "请求体超限"})
            return
        body = handler.rfile.read(length) if length else b""
        gw_id = self._authed(handler, path + ("?" + parsed.query if parsed.query else ""), body)
        if gw_id is None:
            gw_id = self._authed(handler, path, body)
        if gw_id is None:
            # body 已读取完毕，不再二次 drain（避免阻塞等待不存在的后续 body）
            j(403, {"ok": False, "msg": "网关未信任或签名无效"})
            return

        if path == "/api/gw/sync":
            j(200, {"ok": True, "data": {"gen": int(time.time()),
                                         "devices": self.local_directory()}})
            return

        if path == "/api/gw/relay_init":
            req = json.loads(body or b"{}")
            visited = list(req.get("visited", []))
            tid = str(req.get("transfer_id", ""))
            target = str(req.get("target_device_id", ""))
            # V4.9.6：sender_id 绑定校验——非空、限长、且不得冒充本网关已登记设备
            sender_id = str(req.get("sender_id", ""))
            if not sender_id or len(sender_id) > 128 \
                    or sender_id in ctx.mobile.registry.devices:
                j(403, {"ok": False, "msg": "sender_id 非法"})
                return
            if ctx.cfg["device_id"] in visited or len(visited) >= MAX_HOPS:
                j(403, {"ok": False, "msg": "防环：跳数超限或环路"})
                return
            dev = ctx.mobile.registry.get(target)
            if dev is None or dev.get("revoked"):
                j(403, {"ok": False, "msg": "目标设备不存在或已吊销"})
                return
            # V4.9.5：幂等复用须校验 sender/target 一致，且不覆盖 origin_gateway
            existing = ctx.router.get(tid)
            if existing is not None:
                if existing.get("sender_id") != str(req.get("sender_id", "")) \
                        or target not in existing.get("targets", {}):
                    j(409, {"ok": False, "msg": "任务标识冲突"})
                    return
                j(200, {"ok": True, "data": {"transfer_id": tid}})
                return
            visited.append(ctx.cfg["device_id"])
            tr = ctx.router.create(sender_id, "web-relay",
                                   req.get("files", []), [target], tid=tid)
            if tr.get("error"):
                j(403, {"ok": False, "msg": tr["error"]})
                return
            tr["origin_gateway"] = visited[0] if visited else ""
            tr["visited"] = visited
            ctx.router._persist()
            j(200, {"ok": True, "data": {"transfer_id": tid}})
            return

        if path.startswith("/api/gw/relay_chunk"):
            qs = urllib.parse.parse_qs(parsed.query)
            tid = qs.get("transfer_id", [""])[0]
            try:
                offset = int(qs.get("offset", ["-1"])[0])
                fi = int(qs.get("fi", ["-1"])[0])
            except ValueError:
                offset, fi = -1, -1
            name = urllib.parse.unquote(qs.get("name", [""])[0])
            tr = ctx.router.get(tid)
            # V4.9.5：绑定 tid↔origin 网关 + 文件索引 + offset 边界校验，
            # 受信对端不能再写任意任务/造稀疏大文件/同名互踩
            if tr is None or offset < 0 or len(body) > 4 * 1024 * 1024 \
                    or tr.get("origin_gateway") != gw_id \
                    or not 0 <= fi < len(tr["files"]):
                j(400, {"ok": False, "msg": "非法中继分块"})
                return
            fmeta = tr["files"][fi]
            fsize = int(fmeta.get("size", 0))
            if offset + len(body) > fsize:
                j(400, {"ok": False, "msg": "分块越界"})
                return
            ok_name, safe_name, _reason = core.sanitize_received_name(name)
            if not ok_name or not safe_name:
                j(400, {"ok": False, "msg": "文件名非法"})
                return
            # V4.9.6：分块文件名必须与 relay_init 声明一致——否则同一 fi 可被
            # 交替写入两个名字，fmeta["path"] 指向最后写入者，finish 校验被绕过
            declared_ok, declared_safe, _r = core.sanitize_received_name(
                str(fmeta.get("name", "")))
            if not declared_ok or safe_name != declared_safe:
                j(400, {"ok": False, "msg": "文件名与任务声明不一致"})
                return
            d = ctx.router._dir(tid) / str(fi)
            d.mkdir(parents=True, exist_ok=True)
            # V4.9.5：按文件索引隔离子目录，保留原始文件名
            # （索引前缀直接拼文件名会污染发件箱/接收显示名）
            dst = d / safe_name
            mode = "r+b" if dst.exists() else "wb"
            with open(dst, mode) as fo:
                fo.seek(offset)
                fo.write(body)
            fmeta["path"] = str(dst)
            ctx.router._persist()
            j(200, {"ok": True, "data": {"offset": offset + len(body)}})
            return

        if path == "/api/gw/relay_finish":
            req = json.loads(body or b"{}")
            tid = str(req.get("transfer_id", ""))
            tr = ctx.router.get(tid)
            if tr is None:
                j(404, {"ok": False, "msg": "任务不存在"})
                return
            if tr.get("origin_gateway") != gw_id:
                j(403, {"ok": False, "msg": "无权完成该任务"})
                return
            # V4.9.5：完成前核对大小+摘要，残缺/损坏文件不再照发
            from pathlib import Path as _P
            for f in tr["files"]:
                p = _P(f.get("path", ""))
                if not p.is_file() or p.stat().st_size != int(f.get("size", 0)):
                    j(400, {"ok": False, "msg": "分块不完整"})
                    return
                declared = str(f.get("sha256", ""))
                # V4.9.6：sha 缺失即拒绝——受信网关省略摘要不能再跳过完整性校验
                if not declared:
                    j(400, {"ok": False, "msg": "缺少文件摘要，拒绝交付"})
                    return
                if core.sha256_file(p) != declared:
                    j(400, {"ok": False, "msg": "文件摘要校验失败"})
                    return
            ctx.router.dispatch(tid)
            j(200, {"ok": True, "data": {"transfer_id": tid}})
            return

        if path == "/api/gw/transfer_ack":
            req = json.loads(body or b"{}")
            ctx.router.mark_fetched(str(req.get("transfer_id", "")),
                                    str(req.get("target", "")),
                                    str(req.get("fid", "")))
            j(200, {"ok": True})
            return

        if path == "/api/gw/transfer_cancel":
            req = json.loads(body or b"{}")
            tid = str(req.get("transfer_id", ""))
            tr = ctx.router.get(tid)
            if tr is not None and tr.get("origin_gateway") == gw_id:
                ctx.router.cancel(tid)
            j(200, {"ok": True})
            return

        if path == "/api/gw/recover_exec":
            # V4.9.6：恢复码穷举防护——按网关失败计数指数退避（60s 起，上限 10 分钟）
            now_t = time.time()
            fail = self._recover_fail.get(gw_id, [0, 0])
            if now_t < fail[1]:
                j(429, {"ok": False, "msg": "尝试过于频繁，请稍后再试"})
                return
            req = json.loads(body or b"{}")
            digest = str(req.get("code_hash", ""))
            token = secrets.token_urlsafe(32)
            # V4.9.5：查找+清除+轮换在同一把锁内（防双花）；
            # 轮换失败即拒绝（吊销竞态不再复活设备）；registry 变更落盘
            with ctx.mobile.lock:
                dev = None
                for d in ctx.mobile.registry.devices.values():
                    if d.get("revoked") or not d.get("recovery_hash"):
                        continue
                    if time.time() < d.get("recovery_expires", 0) and \
                            hmac.compare_digest(digest, d["recovery_hash"]):
                        dev = d
                        break
                if dev is None:
                    fail[0] += 1
                    fail[1] = now_t + min(60 * fail[0], 600)
                    self._recover_fail[gw_id] = fail
                    j(403, {"ok": False, "msg": "恢复码无效或过期"})
                    return
                self._recover_fail.pop(gw_id, None)
                dev["recovery_hash"] = ""
                dev["recovery_expires"] = 0
                if not ctx.mobile.registry.rotate_credential(
                        dev["id"], hashlib.sha256(token.encode()).hexdigest()):
                    j(403, {"ok": False, "msg": "设备已吊销"})
                    return
                dev["gen"] = int(dev.get("gen", 1)) + 1
                # V4.9.6：new_gateway 限长防持久化文件膨胀
                dev["last_gateway"] = str(req.get("new_gateway", ""))[:128]
                if req.get("name"):
                    dev["name"] = core.clamp_display_name(req["name"], dev["name"])
                # 旧网关路由失效：删除本地会话，待领取文件保留待原页面领取
                for sid in [s["id"] for s in ctx.mobile.sessions.values()
                            if s.get("device_id") == dev["id"]]:
                    ctx.mobile.sessions.pop(sid, None)
                ctx.mobile.registry._persist()
                ctx.mobile._persist()
            j(200, {"ok": True, "data": {"token": token, "device_id": dev["id"],
                                         "name": dev["name"], "gen": dev["gen"]}})
            return

        if path == "/api/gw/message":
            req = json.loads(body or b"{}")
            target = str(req.get("target_device_id", ""))
            msg = req.get("msg") or {}
            sess = next((s for s in ctx.mobile.sessions.values()
                         if s.get("device_id") == target), None)
            if sess is None:
                j(404, {"ok": False, "msg": "目标设备不在本网关"})
                return
            text = str(msg.get("text", ""))[:core.MSG_MAX_CHARS]
            if not text.strip():
                j(400, {"ok": False, "msg": "空消息"})
                return
            ctx.mobile.push_message(sess["id"], {
                "message_id": str(msg.get("message_id", "")) or secrets.token_urlsafe(9),
                "from_id": str(msg.get("from_id", "")),
                "from_name": core.clamp_display_name(msg.get("from_name", "设备")),
                "text": text, "ts": float(msg.get("ts", time.time()))})
            j(200, {"ok": True})
            return

        if path == "/api/gw/recover_verify":
            req = json.loads(body or b"{}")
            dev = ctx.mobile.registry.get(str(req.get("device_id", "")))
            ok = bool(dev) and not dev.get("revoked") and \
                hmac.compare_digest(str(dev.get("recovery_hash", "")),
                                    str(req.get("code_hash", "")))
            j(200 if ok else 403, {"ok": ok})
            return

        j(404, {"ok": False, "msg": "未知网关接口"})

    def stop(self):
        self._stop.set()
