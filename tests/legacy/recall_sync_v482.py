# -*- coding: utf-8 -*-
"""V4.8.2 撤回双向同步集成测试：A、B 两个真实 HTTP 实例（lan_core），A 发 → B 收 → A 撤回 → B 同步撤回。
另覆盖：超时撤回返回 HASH_RECALL_WINDOW、非本人撤回返回 UNTRUSTED、群发撤回标记所有副本。"""
import http.client, json, queue, socket, sys, tempfile, threading, time, uuid, urllib.parse
from pathlib import Path

BASE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BASE / "src"))
import lan_core as core

FAILS, CHECKS = [], 0


def check(name, cond, detail=""):
    global CHECKS
    CHECKS += 1
    print(("OK   " if cond else "FAIL ") + name + (f"   {detail}" if detail else ""))
    if not cond:
        FAILS.append(name)


def free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


class PeerTable:
    def __init__(self):
        self.peers = {}

    def add(self, n):
        self.peers[n.device_id] = {"id": n.device_id, "name": n.name, "ip": "127.0.0.1", "port": n.port}

    def get_peer(self, pid):
        return self.peers.get(pid)

    def resolve_target(self, pid):
        return self.peers.get(pid)


class Node:
    def __init__(self, name, root, port):
        self.name, self.port = name, port
        self.device_id = f"rc-{name}-{uuid.uuid4().hex[:6]}"
        root.mkdir(parents=True, exist_ok=True)
        (root / "share").mkdir(exist_ok=True)
        self.cfg = {"device_id": self.device_id, "share_dir": str(root / "share"), "receive_mode": core.POLICY_OPEN,
                    "archive_by_category": False, "web_share_enabled": False, "trusted_devices": {}, "notes": {}}
        self.events = queue.Queue()
        Ctx = type("Ctx", (), {})
        self.ctx = Ctx()
        self.ctx.cfg, self.ctx.host_name, self.ctx.event_queue = self.cfg, name, self.events
        self.ctx.tasks = core.TaskManager(self.events)
        self.ctx.quota = core.QuotaManager(self.cfg)
        shell = type("Shell", (), {})()
        shell.cfg, shell.host_name, shell.event_queue = self.cfg, name, self.events
        shell.discovery = PeerTable()
        self.peer_table = shell.discovery
        self.messages = core.MessageManager(shell, path=root / "messages.json")
        self.ctx.messages = self.messages
        self.ctx.discovery = shell.discovery
        self.server = core.StrictHTTPServer(("127.0.0.1", port), core.make_handler(self.ctx))
        self.server.daemon_threads = True
        threading.Thread(target=self.server.serve_forever, kwargs={"poll_interval": 0.2}, daemon=True).start()

    def post(self, path, payload):
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        c.request("POST", path, body, {"Content-Type": "application/json; charset=utf-8",
                                       "Content-Length": str(len(body))})
        r = c.getresponse()
        raw = r.read().decode("utf-8", "ignore")
        c.close()
        try:
            return r.status, json.loads(raw)
        except ValueError:
            return r.status, {"raw": raw}

    def stop(self):
        try:
            self.server.shutdown()
            self.server.server_close()
        except Exception:
            pass
        self.messages._stop.set()


def msg_in(node, mid):
    found = node.messages.find_message(mid)
    if not found:
        return None
    return found[1] if isinstance(found, tuple) else found


def main():
    tmp = Path(tempfile.mkdtemp(prefix="jdrop-recall-"))
    nodes = []
    try:
        a = Node("Alice", tmp / "a", free_port())
        b = Node("Bob", tmp / "b", free_port())
        c = Node("Carol", tmp / "c", free_port())
        nodes = [a, b, c]
        for s in nodes:
            for d in nodes:
                if s is not d:
                    s.peer_table.add(d)

        # ---- R1 单聊：A 发给 B，A 本地记录 out，B 收到 in；A 撤回 → B 同步 ----
        print("\n--- R1 单聊撤回双向同步 ---")
        mid = f"m-{uuid.uuid4().hex[:8]}"
        # A 本地写入 out 消息（模拟 compose_out 落库）
        with a.messages.lock:
            conv = a.messages._conv(b.device_id, "Bob")
            conv["messages"].append({"message_id": mid, "kind": "text", "direction": "out", "from_id": a.device_id,
                                     "to_id": b.device_id, "text": "secret", "ts": time.time(), "status": "sent",
                                     "recalled": False})
            a.messages._persist()
        # B 通过 HTTP 收到
        code, resp = b.post("/api/message", {"message_id": mid, "from_id": a.device_id, "from_name": "Alice",
                                             "to_id": b.device_id, "text": "secret", "ts": time.time()})
        check("R1 B 收到消息", code == 200 and resp.get("ok"))
        ok, cd, msg = a.messages.recall(mid, a.device_id)
        check("R1 A 撤回返回 OK", ok and cd == "OK", f"{cd} {msg}")
        check("R1 A 本地 recalled=True", msg_in(a, mid).get("recalled") is True)
        deadline = time.monotonic() + 5
        bm = None
        while time.monotonic() < deadline:
            bm = msg_in(b, mid)
            if bm and bm.get("recalled"):
                break
            time.sleep(0.1)
        check("R1 B 端通过 HTTP 同步撤回", bm is not None and bm.get("recalled") is True)

        # ---- R2 对方离线：返回 OK_OFFLINE，不阻塞 ----
        print("\n--- R2 对方不在线 ---")
        mid2 = f"m-{uuid.uuid4().hex[:8]}"
        a.peer_table.peers.pop(c.device_id)  # Carol 下线
        with a.messages.lock:
            conv = a.messages._conv(c.device_id, "Carol")
            conv["messages"].append({"message_id": mid2, "kind": "text", "direction": "out", "from_id": a.device_id,
                                     "to_id": c.device_id, "text": "x", "ts": time.time(), "status": "sent", "recalled": False})
            a.messages._persist()
        ok2, cd2, msg2 = a.messages.recall(mid2, a.device_id)
        check("R2 离线撤回 OK_OFFLINE 且本地标记", ok2 and cd2 == "OK_OFFLINE" and msg_in(a, mid2).get("recalled"),
              f"{cd2}")

        # ---- R3 超时 / 非本人 ----
        print("\n--- R3 拒绝路径 ---")
        mid3 = f"m-{uuid.uuid4().hex[:8]}"
        with a.messages.lock:
            conv = a.messages._conv(b.device_id, "Bob")
            conv["messages"].append({"message_id": mid3, "kind": "text", "direction": "out", "from_id": a.device_id,
                                     "to_id": b.device_id, "text": "old", "ts": time.time() - 300, "status": "sent",
                                     "recalled": False})
        ok3, cd3, _ = a.messages.recall(mid3, a.device_id)
        check("R3 超时返回 HASH_RECALL_WINDOW", not ok3 and cd3 == "HASH_RECALL_WINDOW", cd3)
        ok4, cd4, _ = a.messages.recall(mid, b.device_id)  # B 冒充撤回 A 的消息
        check("R3 非本人返回 UNTRUSTED", not ok4 and cd4 == "UNTRUSTED", cd4)
        # B 自己（接收端）收到 A 的撤回请求后再次收到同请求 → 幂等
        code5, _ = b.post("/api/message/recall", {"message_id": mid, "from_id": a.device_id})
        check("R3 重复撤回请求幂等 200", code5 == 200, str(code5))

        # ---- R4 群发：A 群发给 B、C（同 batch），撤回 → B、C 都同步 ----
        print("\n--- R4 群发撤回 ---")
        a.peer_table.add(c)
        batch = f"bt-{uuid.uuid4().hex[:6]}"
        mids = []
        for i, tgt in enumerate((b, c)):
            m = f"{batch}-{i}"
            mids.append(m)
            code_g, resp_g = tgt.post("/api/message", {"message_id": m, "from_id": a.device_id, "from_name": "Alice",
                                                       "to_id": tgt.device_id, "batch_id": batch, "text": f"g{i}",
                                                       "ts": time.time()})
            check(f"R4 {tgt.name} 收到群发", code_g == 200 and resp_g.get("ok") and msg_in(tgt, m) is not None, f"{code_g} {str(resp_g)[:100]}")
            with a.messages.lock:
                conv = a.messages._conv(tgt.device_id, tgt.name)
                conv["messages"].append({"message_id": m, "kind": "text", "direction": "out", "from_id": a.device_id,
                                         "to_id": tgt.device_id, "batch_id": batch, "text": f"g{i}", "ts": time.time(),
                                         "status": "sent", "recalled": False})
            a.messages._persist()
        ok6, cd6, msg6 = a.messages.recall(mids[0], a.device_id)
        check("R4 撤回群发其中一条返回 OK", ok6, f"{cd6} {msg6}")
        check("R4 A 本地同 batch 全部标记", all(msg_in(a, m).get("recalled") for m in mids))
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline:
            if all((msg_in(n, m) or {}).get("recalled") for n, m in ((b, mids[0]), (c, mids[1]))):
                break
            time.sleep(0.1)
        if not ((msg_in(b, mids[0]) or {}).get("recalled") and (msg_in(c, mids[1]) or {}).get("recalled")):
            print("DBG A peers:", list(a.peer_table.peers.keys()), "| B.id=", b.device_id, "C.id=", c.device_id)
            print("DBG A batch msgs:", [(x.get("to_id"), x.get("message_id")) for cc in a.messages.store["conversations"].values()
                                     for x in cc["messages"] if x.get("batch_id") == batch])
            print("DBG B mids[0]:", msg_in(b, mids[0]), "| has mids[1]?", msg_in(b, mids[1]))
            print("DBG C mids[1]:", msg_in(c, mids[1]), "| has mids[0]?", msg_in(c, mids[0]))
        check("R4 B、C 两端均同步撤回",
              (msg_in(b, mids[0]) or {}).get("recalled") is True and (msg_in(c, mids[1]) or {}).get("recalled") is True)
    finally:
        for n in nodes:
            n.stop()
        import shutil
        shutil.rmtree(tmp, ignore_errors=True)
    print(f"\n===== 撤回双向：{CHECKS - len(FAILS)}/{CHECKS} 通过 =====")
    for f in FAILS:
        print("  -", f)
    return 1 if FAILS else 0


if __name__ == "__main__":
    sys.exit(main())
