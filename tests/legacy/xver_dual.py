# -*- coding: utf-8 -*-
"""V4.8.0 新旧版本互通验收（规范：必须进行新旧版本双向通信 / 群发 / 大文件 / 断点恢复 / 数据兼容）。

A 端 = 旧版后端 lan_drop（V4.7.x Tk 版，协议实现原样）
B 端 = 新版后端 lan_core（V4.8.0 Qt 版剥离出来的纯后端）
两端各自独立数据目录 / 共享目录 / HTTP 端口，走真实回环 HTTP，不 mock 网络层。

覆盖：
  X1 发现报文解析互通（旧版 announce → 新版成员表 / 反向）
  X2 消息双向送达 + 幂等
  X3 群发（新版 → 多个旧版目标 / 旧版 → 多个新版目标）
  X4 大文件双向传输（SHA256 一致）
  X5 断点续传双向
  X6 失败可恢复
  X7 用户数据兼容：旧版 lan_drop 写的 messages/records 文件，新版 MessageManager 原样读取
"""
from __future__ import annotations

import hashlib, http.client, json, os, queue, shutil, socket, sys, tempfile, threading, time
import urllib.parse, uuid
from pathlib import Path

BASE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BASE / "src"))

import lan_drop as old          # 旧版（Tk 版后端）
import lan_core as new          # 新版（Qt 版后端）

FAILURES, CHECKS = [], 0


def check(name, cond, detail=""):
    global CHECKS
    CHECKS += 1
    print(("OK   " if cond else "FAIL ") + name + (f"   {detail}" if detail else ""))
    if not cond:
        FAILURES.append(name)
    return cond


def sha256_file(p: Path) -> str:
    h = hashlib.sha256()
    with open(p, "rb") as f:
        for c in iter(lambda: f.read(1 << 20), b""):
            h.update(c)
    return h.hexdigest()


class _PeerTable:
    def __init__(self):
        self.peers = {}

    def add(self, node):
        self.peers[node.device_id] = {"id": node.device_id, "name": node.name,
                                      "ip": "127.0.0.1", "port": node.port}

    def get_peer(self, pid):
        return self.peers.get(pid)

    def resolve_target(self, pid):
        return self.peers.get(pid)


class Node:
    """mod = old(lan_drop) | new(lan_core)。"""

    def __init__(self, name: str, mod, root: Path, port: int, mode=None):
        self.name, self.mod, self.port = name, mod, port
        self.label = f"{name}[{'旧' if mod is old else '新'}]"
        self.device_id = f"x-{name}-{uuid.uuid4().hex[:8]}"
        self.share = root / "share"
        self.share.mkdir(parents=True, exist_ok=True)
        self.data_dir = root / "data"
        self.data_dir.mkdir(parents=True, exist_ok=True)
        # 重定向该实例的数据文件到独立目录（两个模块都用模块级 PATH 常量）
        for attr in ("MESSAGES_PATH", "RECV_RECORDS_PATH", "SENT_RECORDS_PATH", "GRANTS_PATH",
                     "REQUESTS_PATH", "QUOTA_PATH", "TASKS_PATH", "RECALL_PENDING_PATH"):
            if hasattr(mod, attr):
                setattr(mod, attr, self.data_dir / (attr.lower().replace("_path", "") + ".json"))
        self.cfg = {"device_id": self.device_id, "share_dir": str(self.share),
                    "receive_mode": mode or mod.POLICY_OPEN, "archive_by_category": False,
                    "web_share_enabled": False, "trusted_devices": {}, "notes": {}}
        self.events = queue.Queue()
        Ctx = type("Ctx", (), {})
        self.ctx = Ctx()
        self.ctx.cfg = self.cfg
        self.ctx.host_name = name
        self.ctx.event_queue = self.events
        self.ctx.tasks = mod.TaskManager(self.events)
        self.ctx.quota = mod.QuotaManager(self.cfg)
        shell = type("Shell", (), {})()
        shell.cfg, shell.host_name, shell.event_queue = self.cfg, name, self.events
        shell.discovery = _PeerTable()
        self.peer_table = shell.discovery
        self.messages = mod.MessageManager(shell)
        self.ctx.messages = self.messages
        self.ctx.discovery = shell.discovery
        self.server = mod.StrictHTTPServer(("127.0.0.1", port), mod.make_handler(self.ctx))
        self.server.daemon_threads = True
        threading.Thread(target=self.server.serve_forever, kwargs={"poll_interval": 0.2}, daemon=True).start()

    def post_json(self, path, payload, timeout=10):
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=timeout)
        c.request("POST", path, body, {"Content-Type": "application/json; charset=utf-8",
                                       "Content-Length": str(len(body))})
        r = c.getresponse()
        raw = r.read().decode("utf-8", "ignore")
        c.close()
        try:
            return r.status, json.loads(raw)
        except ValueError:
            return r.status, {"ok": False, "raw": raw}

    def get_json(self, path, timeout=10):
        c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=timeout)
        c.request("GET", path)
        r = c.getresponse()
        raw = r.read().decode("utf-8", "ignore")
        c.close()
        try:
            return r.status, json.loads(raw)
        except ValueError:
            return r.status, {"ok": False, "raw": raw}

    def send_file(self, port, src: Path, file_id, task_id, offset=0, truncate_at=None, declare_sha=None):
        """发送端用 **本模块** 的分块常量与头格式，接收端为对端模块。"""
        size = src.stat().st_size
        sha = declare_sha or sha256_file(src)
        payload_len = size - offset
        if truncate_at is not None:
            payload_len = min(payload_len, truncate_at)
        conn = http.client.HTTPConnection("127.0.0.1", port, timeout=60)
        conn.putrequest("POST", "/upload")
        conn.putheader("Content-Length", str(size - offset))
        conn.putheader("X-File-Id", file_id)
        conn.putheader("X-Task-Id", task_id)
        conn.putheader("X-From-Id", self.device_id)
        conn.putheader("X-From", urllib.parse.quote(self.name))
        conn.putheader("X-File-Name", urllib.parse.quote(src.name))
        conn.putheader("X-Size", str(size))
        conn.putheader("X-Sha256", sha)
        conn.endheaders()
        sent = 0
        with open(src, "rb") as f:
            f.seek(offset)
            while sent < payload_len:
                chunk = f.read(min(self.mod.CHUNK_SIZE, payload_len - sent))
                if not chunk:
                    break
                conn.send(chunk)
                sent += len(chunk)
        if truncate_at is not None:
            conn.close()
            return None, {"interrupted": True, "sent": sent}
        try:
            r = conn.getresponse()
            raw = r.read().decode("utf-8", "ignore")
            conn.close()
            try:
                return r.status, json.loads(raw)
            except ValueError:
                return r.status, {"ok": False, "raw": raw}
        except Exception as e:
            return None, {"error": str(e)}

    def stop(self):
        try:
            self.server.shutdown()
            self.server.server_close()
        except Exception:
            pass
        self.messages._stop.set()


def free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


# ---------------------------------------------------------------------------
def x1_discovery(a, b):
    print("\n--- X1 发现报文互通 ---")
    # 旧版 announce → 新版解析
    msg = {"type": "announce", "id": a.device_id, "name": a.name, "port": a.port,
           "mode": a.cfg["receive_mode"], "version": old.APP_VERSION, "group_chat": 1}
    probe = type("P", (), {"device_id": b.device_id})()
    peer = new.DiscoveryService._peer_from_message(probe, msg, ("127.0.0.1", a.port))
    check("X1 旧版 announce → 新版解析出成员", peer is not None and peer["port"] == a.port)
    # 新版 announce → 旧版解析
    msg2 = {"type": "announce", "id": b.device_id, "name": b.name, "port": b.port,
            "mode": b.cfg["receive_mode"], "version": new.APP_VERSION, "group_chat": 1}
    probe2 = type("P", (), {"device_id": a.device_id})()
    peer2 = old.DiscoveryService._peer_from_message(probe2, msg2, ("127.0.0.1", b.port))
    check("X1 新版 announce → 旧版解析出成员", peer2 is not None and peer2["port"] == b.port)


def x2_message(a, b):
    print("\n--- X2 消息双向送达 + 幂等 ---")
    for s, r in ((a, b), (b, a)):
        mid = f"x-{uuid.uuid4().hex}"
        code, resp = r.post_json("/api/message", {
            "message_id": mid, "from_id": s.device_id, "from_name": s.name,
            "to_id": r.device_id, "text": f"{s.label}→{r.label}", "ts": time.time()})
        check(f"X2 {s.label} → {r.label} 送达 200", code == 200 and resp.get("ok"), f"{code}")
        r.post_json("/api/message", {"message_id": mid, "from_id": s.device_id, "from_name": s.name,
                                     "to_id": r.device_id, "text": "dup", "ts": time.time()})
        conv = r.messages.store.get("conversations", {}).get(s.device_id, {})
        hits = [m for m in conv.get("messages", []) if m.get("message_id") == mid]
        check(f"X2 {r.label} 重复投递幂等（1 条）", len(hits) == 1, f"count={len(hits)}")


def x3_multicast(sender, targets):
    print(f"\n--- X3 群发：{sender.label} → {len(targets)} 目标 ---")
    batch = f"b-{uuid.uuid4().hex[:8]}"
    for i, t in enumerate(targets):
        code, resp = t.post_json("/api/message", {
            "message_id": f"{batch}-{i}", "from_id": sender.device_id, "from_name": sender.name,
            "to_id": t.device_id, "batch_id": batch, "text": f"群发 {i}", "ts": time.time()})
        check(f"X3 → {t.label} 收到", code == 200 and resp.get("ok"))
    for t in targets:
        conv = t.messages.store.get("conversations", {}).get(sender.device_id, {})
        hits = [m for m in conv.get("messages", []) if m.get("batch_id") == batch]
        check(f"X3 {t.label} 恰好一份", len(hits) == 1, f"count={len(hits)}")


def x4_bigfile(sender, receiver, src):
    print(f"\n--- X4 大文件：{sender.label} → {receiver.label} ---")
    fid, tid = uuid.uuid4().hex, f"t-{uuid.uuid4().hex[:8]}"
    t0 = time.time()
    code, resp = sender.send_file(receiver.port, src, fid, tid)
    dt = time.time() - t0
    check("X4 上传 200", code == 200 and resp.get("ok"), f"{code} {resp}")
    dest = receiver.share / src.name
    check("X4 目标存在", dest.exists())
    if dest.exists():
        check("X4 SHA256 一致", sha256_file(dest) == sha256_file(src))
        mb = src.stat().st_size / 1024 ** 2
        print(f"     吞吐 {mb:.0f} MiB / {dt:.2f}s = {mb / max(dt, .001):.1f} MiB/s")
    check("X4 无 .part 残留", not list(receiver.share.glob(f". {fid}.part*")))


def x5_resume(sender, receiver, src):
    print(f"\n--- X5 断点续传：{sender.label} → {receiver.label} ---")
    fid, tid = uuid.uuid4().hex, f"r-{uuid.uuid4().hex[:8]}"
    size = src.stat().st_size
    sender.send_file(receiver.port, src, fid, tid, truncate_at=size // 2)
    part = receiver.share / f". {fid}.part"
    # 等待 .part 落盘稳定（接收端以 CHUNK_SIZE 分块写盘，大小连续两次采样一致视为稳定）
    landed = -1
    deadline = time.monotonic() + 10
    while time.monotonic() < deadline:
        if part.exists():
            cur = part.stat().st_size
            if cur > 0 and cur == landed:
                break
            landed = cur
        time.sleep(0.25)
    check("X5 中断保留 .part", part.exists() and landed > 0, f"landed={landed}")
    if not part.exists() or landed <= 0:
        return
    q = f"/api/resume?task_id={tid}&file_id={fid}&size={size}&sha={sha256_file(src)}"
    code, resp = receiver.get_json(q)
    offset = resp.get("data", {}).get("offset", -1)
    check("X5 服务端返回偏移", code == 200 and offset == landed, f"offset={offset} landed={landed}")
    code, resp = sender.send_file(receiver.port, src, fid, tid, offset=offset)
    check("X5 续传 200", code == 200 and resp.get("ok"), f"{code} {resp}")
    dest = receiver.share / src.name
    check("X5 续传后完整", dest.exists() and sha256_file(dest) == sha256_file(src))


def x6_failure(sender, receiver, src):
    print(f"\n--- X6 失败可恢复：{sender.label} → {receiver.label} ---")
    fid, tid = uuid.uuid4().hex, f"bad-{uuid.uuid4().hex[:8]}"
    code, resp = sender.send_file(receiver.port, src, fid, tid, declare_sha="0" * 64)
    check("X6 摘要不符被拒", code is not None and code >= 400, f"{code}")
    check("X6 拒绝后清理 .part", not list(receiver.share.glob(f". {fid}.part*")))
    code, resp = sender.send_file(receiver.port, src, fid, tid)
    check("X6 修正后重发成功", code == 200 and resp.get("ok"))


def x7_data_compat(tmp):
    print("\n--- X7 用户数据兼容：旧版写 → 新版读 ---")
    # 用旧版 MessageManager 写入一份会话数据
    d_old = tmp / "compat_old"
    d_old.mkdir()
    for attr in ("MESSAGES_PATH",):
        setattr(old, attr, d_old / "messages.json")
    shell = type("S", (), {})()
    shell.cfg = {"device_id": "compat-me", "share_dir": str(d_old)}
    shell.host_name = "Me"
    shell.event_queue = queue.Queue()
    shell.discovery = _PeerTable()
    mm_old = old.MessageManager(shell)
    mm_old._conv("peer-old")["messages"].append({
        "message_id": "m-old-1", "kind": "text", "direction": "in", "text": "旧版写入",
        "ts": time.time(), "from_id": "peer-old", "status": "read"})
    mm_old._persist()
    mm_old._stop.set()
    # 新版读取同一文件
    d_new = tmp / "compat_new"
    d_new.mkdir()
    shutil.copy(d_old / "messages.json", d_new / "messages.json")
    new.MESSAGES_PATH = d_new / "messages.json"
    shell2 = type("S", (), {})()
    shell2.cfg = {"device_id": "compat-me", "share_dir": str(d_new)}
    shell2.host_name = "Me"
    shell2.event_queue = queue.Queue()
    shell2.discovery = _PeerTable()
    mm_new = new.MessageManager(shell2)
    conv = mm_new.store.get("conversations", {}).get("peer-old", {})
    hits = [m for m in conv.get("messages", []) if m.get("message_id") == "m-old-1"]
    check("X7 新版读到旧版消息", len(hits) == 1 and hits[0]["text"] == "旧版写入")
    # 新版写入 → 旧版读取（反向）
    mm_new._conv("peer-old")["messages"].append({
        "message_id": "m-new-1", "kind": "text", "direction": "out", "text": "新版写入",
        "ts": time.time(), "status": "sent"})
    mm_new._persist()
    mm_new._stop.set()
    old.MESSAGES_PATH = d_new / "messages.json"
    shell3 = type("S", (), {})()
    shell3.cfg = shell.cfg
    shell3.host_name = "Me"
    shell3.event_queue = queue.Queue()
    shell3.discovery = _PeerTable()
    mm_old2 = old.MessageManager(shell3)
    conv2 = mm_old2.store.get("conversations", {}).get("peer-old", {})
    hits2 = [m for m in conv2.get("messages", []) if m.get("message_id") == "m-new-1"]
    check("X7 旧版读到新版消息", len(hits2) == 1 and hits2[0]["text"] == "新版写入")
    mm_old2._stop.set()
    # 配置文件字段兼容
    cfg_keys_new = set(new.load_config.__doc__ or "")  # 占位，真实检查在下方
    import inspect
    src_old = inspect.getsource(old.load_config)
    src_new = inspect.getsource(new.load_config)
    keys_old = set(__import__("re").findall(r'cfg\.setdefault\("(\w+)"', src_old)) | \
        set(__import__("re").findall(r'"(\w+)":\s', src_old))
    keys_new = set(__import__("re").findall(r'cfg\.setdefault\("(\w+)"', src_new)) | \
        set(__import__("re").findall(r'"(\w+)":\s', src_new))
    check("X7 配置键集合一致（新 ⊇ 旧）", keys_old <= keys_new,
          f"missing={sorted(keys_old - keys_new)}")


def main():
    size_mb = 32
    for i, a in enumerate(sys.argv):
        if a == "--size-mb" and i + 1 < len(sys.argv):
            size_mb = int(sys.argv[i + 1])
    tmp = Path(tempfile.mkdtemp(prefix="jdrop-xver-"))
    print(f"工作目录 {tmp}")
    nodes = []
    try:
        a = Node("Alice", old, tmp / "a", free_port())     # 旧版
        b = Node("Bob", new, tmp / "b", free_port())       # 新版
        extra_old = [Node(f"O{i}", old, tmp / f"o{i}", free_port()) for i in range(2)]
        extra_new = [Node(f"N{i}", new, tmp / f"n{i}", free_port()) for i in range(2)]
        nodes = [a, b] + extra_old + extra_new
        for s in nodes:
            for d in nodes:
                if s is not d:
                    s.peer_table.add(d)
        x1_discovery(a, b)
        x2_message(a, b)
        x3_multicast(a, [b] + extra_new)   # 旧 → 新
        x3_multicast(b, [a] + extra_old)   # 新 → 旧
        big = tmp / f"big_{size_mb}MiB.bin"
        with open(big, "wb") as f:
            blk = os.urandom(1 << 20)
            for _ in range(size_mb):
                f.write(blk)
        x4_bigfile(a, b, big)   # 旧 → 新
        x4_bigfile(b, a, big)   # 新 → 旧
        small = tmp / "resume.bin"
        small.write_bytes(os.urandom(8 << 20))
        x5_resume(a, b, small)
        x5_resume(b, a, small)
        bad = tmp / "bad.bin"
        bad.write_bytes(os.urandom(2 << 20))
        x6_failure(a, b, bad)
        x6_failure(b, a, bad)
        for n in nodes:
            n.stop()
        nodes = []
        x7_data_compat(tmp)
    finally:
        for n in nodes:
            n.stop()
        shutil.rmtree(tmp, ignore_errors=True)
    print(f"\n===== 新旧互通：{CHECKS - len(FAILURES)}/{CHECKS} 通过 =====")
    for f in FAILURES:
        print("  -", f)
    return 1 if FAILURES else 0


if __name__ == "__main__":
    sys.exit(main())
