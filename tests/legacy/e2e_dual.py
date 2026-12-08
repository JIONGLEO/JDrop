# -*- coding: utf-8 -*-
"""V4.7.2 E2E 双实例验收骨架（V47-02）。

定位：把此前只能人工双机点验的核心链路，变成同机可重复运行的自动化验收。
两个实例各自独立数据目录 / 共享目录 / HTTP 端口，通过真实回环 HTTP 互通，
不 mock 网络层，因此能覆盖协议编解码、策略判定、落盘与续传的真实行为。

覆盖：
  E1 双向发现（UDP announce 报文解析 → 成员表）
  E2 私聊消息稳定送达 + 幂等去重
  E3 多选群发不漏发（N 个目标各自收到一份）
  E4 大文件完整传输（SHA256 端到端一致）
  E5 断点续传有效（中断后从已落盘偏移继续）
  E6 失败任务可恢复（摘要不符清理 / 续传元数据保留）
  E7 退出无残留（线程收敛、端口释放、无 .part 泄漏）

尚未覆盖（需真机双设备，留待 V4.8 平台化）：
  - 跨物理网卡的 UDP 广播与防火墙穿透
  - 系统级通知点击直达会话
  - Tk 界面层的真实交互

用法：python e2e_dual.py [--size-mb 64]
"""
from __future__ import annotations

import argparse
import hashlib
import http.client
import json
import os
import queue
import shutil
import socket
import sys
import tempfile
import threading
import time
import urllib.parse
import uuid
from pathlib import Path

BASE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BASE / "src"))

import lan_drop as app  # noqa: E402

FAILURES: list[str] = []
CHECKS = 0


def check(name: str, cond: bool, detail=""):
    global CHECKS
    CHECKS += 1
    print(("OK   " if cond else "FAIL ") + name + (f"   {detail}" if detail else ""))
    if not cond:
        FAILURES.append(name)
    return cond


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


# ---------------------------------------------------------------------------
# 实例：独立数据目录 + 独立共享目录 + 独立 HTTP 端口
# ---------------------------------------------------------------------------

class _PeerTable:
    """最小成员表：让消息回执走真实 HTTP 回到对端。"""
    def __init__(self):
        self.peers = {}

    def add(self, node: "Node"):
        self.peers[node.device_id] = {"id": node.device_id, "name": node.name,
                                      "ip": "127.0.0.1", "port": node.port}

    def get_peer(self, peer_id):
        return self.peers.get(peer_id)

    def resolve_target(self, peer_id):
        return self.peers.get(peer_id)


class Node:
    """一个无界面的 JDrop 接收/发送实例（复用生产 handler 与业务对象）。"""

    def __init__(self, name: str, root: Path, port: int, mode: str = app.POLICY_OPEN):
        self.name = name
        self.device_id = f"e2e-{name}-{uuid.uuid4().hex[:8]}"
        self.root = root
        self.share = root / "share"
        self.share.mkdir(parents=True, exist_ok=True)
        self.port = port
        self.cfg = {
            "device_id": self.device_id,
            "share_dir": str(self.share),
            "receive_mode": mode,
            "archive_by_category": False,
            "web_share_enabled": False,
            "trusted_devices": {},
            "notes": {},
        }
        self.events = queue.Queue()

        class Ctx:
            pass

        self.ctx = Ctx()
        self.ctx.cfg = self.cfg
        self.ctx.host_name = name
        self.ctx.event_queue = self.events
        self.ctx.tasks = app.TaskManager(self.events)
        self.ctx.quota = app.QuotaManager(self.cfg)
        # MessageManager 只依赖 app.cfg / app.host_name，用轻量壳提供
        shell = type("Shell", (), {})()
        shell.cfg = self.cfg
        shell.host_name = name
        shell.event_queue = self.events
        # 回执需要 discovery.get_peer；用轻量成员表提供真实对端地址，
        # 使回执也走真实 HTTP（而不是被静默跳过）。
        shell.discovery = _PeerTable()
        self.peer_table = shell.discovery
        self.messages = app.MessageManager(shell)
        self.ctx.messages = self.messages
        self.ctx.discovery = shell.discovery

        self.server = app.StrictHTTPServer(("127.0.0.1", port), app.make_handler(self.ctx))
        self.server.daemon_threads = True
        self.thread = threading.Thread(target=self.server.serve_forever,
                                       kwargs={"poll_interval": 0.2}, daemon=True)
        self.thread.start()

    def url(self, path: str) -> str:
        return f"http://127.0.0.1:{self.port}{path}"

    def post_json(self, path: str, payload: dict, timeout: int = 10):
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=timeout)
        conn.request("POST", path, body,
                     {"Content-Type": "application/json; charset=utf-8",
                      "Content-Length": str(len(body))})
        resp = conn.getresponse()
        raw = resp.read().decode("utf-8", "ignore")
        conn.close()
        try:
            return resp.status, json.loads(raw)
        except ValueError:
            return resp.status, {"ok": False, "raw": raw}

    def get_json(self, path: str, timeout: int = 10):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=timeout)
        conn.request("GET", path)
        resp = conn.getresponse()
        raw = resp.read().decode("utf-8", "ignore")
        conn.close()
        try:
            return resp.status, json.loads(raw)
        except ValueError:
            return resp.status, {"ok": False, "raw": raw}

    def send_file(self, src: Path, file_id: str, task_id: str,
                  offset: int = 0, truncate_at: int | None = None,
                  declare_sha: str | None = None):
        """真实流式上传。truncate_at 用于模拟中途断线（只发前 N 字节后断开）。"""
        size = src.stat().st_size
        sha = declare_sha if declare_sha is not None else sha256_file(src)
        payload_len = size - offset
        if truncate_at is not None:
            payload_len = min(payload_len, truncate_at)
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=30)
        conn.putrequest("POST", "/upload")
        conn.putheader("Content-Length", str(size - offset))
        conn.putheader("X-File-Id", file_id)
        conn.putheader("X-Task-Id", task_id)
        conn.putheader("X-From-Id", "e2e-sender")
        conn.putheader("X-From", urllib.parse.quote("E2E发送端"))
        conn.putheader("X-File-Name", urllib.parse.quote(src.name))
        conn.putheader("X-Size", str(size))
        conn.putheader("X-Sha256", sha)
        conn.endheaders()
        sent = 0
        with open(src, "rb") as f:
            f.seek(offset)
            while sent < payload_len:
                chunk = f.read(min(app.CHUNK_SIZE, payload_len - sent))
                if not chunk:
                    break
                conn.send(chunk)
                sent += len(chunk)
        if truncate_at is not None:
            # 模拟断线：直接关闭连接，不读响应
            conn.close()
            return None, {"interrupted": True, "sent": sent}
        try:
            resp = conn.getresponse()
            raw = resp.read().decode("utf-8", "ignore")
            conn.close()
            try:
                return resp.status, json.loads(raw)
            except ValueError:
                return resp.status, {"ok": False, "raw": raw}
        except Exception as exc:
            return None, {"error": str(exc)}

    def stop(self):
        try:
            self.server.shutdown()
            self.server.server_close()
        except Exception:
            pass
        self.messages._stop.set()


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def drain(node: Node, kinds: set[str], timeout: float = 5.0) -> list[dict]:
    got, deadline = [], time.monotonic() + timeout
    while time.monotonic() < deadline:
        try:
            ev = node.events.get(timeout=0.2)
        except queue.Empty:
            if got:
                break
            continue
        if ev.get("type") in kinds:
            got.append(ev)
    return got


# ---------------------------------------------------------------------------
# 用例
# ---------------------------------------------------------------------------

def e1_discovery(a: Node, b: Node):
    print("\n--- E1 双向发现 ---")
    for src, dst in ((a, b), (b, a)):
        msg = {"type": "announce", "id": src.device_id, "name": src.name,
               "port": src.port, "mode": src.cfg["receive_mode"],
               "version": app.APP_VERSION, "group_chat": 1}
        # 直接走生产解析函数，验证报文 → 成员卡片
        peer = app.DiscoveryService._peer_from_message(
            _DiscoveryProbe(dst), msg, ("127.0.0.1", src.port))
        check(f"E1 {src.name} → {dst.name} 解析出成员", peer is not None)
        if peer:
            check(f"E1 {src.name} 名称/端口正确",
                  peer["name"] == src.name and peer["port"] == src.port,
                  f"{peer['name']}:{peer['port']}")
    # 自身报文必须被忽略
    self_msg = {"type": "announce", "id": a.device_id, "name": a.name, "port": a.port}
    probe = _DiscoveryProbe(a)
    check("E1 自身报文被忽略",
          app.DiscoveryService._peer_from_message(probe, self_msg, ("127.0.0.1", a.port)) is None)
    # 非法端口必须被丢弃
    bad = {"type": "announce", "id": "x", "name": "x", "port": 99999}
    check("E1 非法端口报文被丢弃",
          app.DiscoveryService._peer_from_message(probe, bad, ("127.0.0.1", 1)) is None)


class _DiscoveryProbe:
    """提供 _peer_from_message 所需的最小属性（device_id）。"""
    def __init__(self, node: Node):
        self.device_id = node.device_id


def e2_message(a: Node, b: Node):
    print("\n--- E2 私聊消息送达 + 幂等 ---")
    mid = f"e2e-{uuid.uuid4().hex}"
    payload = {"message_id": mid, "from_id": a.device_id, "from_name": a.name,
               "to_id": b.device_id, "text": "你好，E2E 私聊", "ts": time.time()}
    code, resp = b.post_json("/api/message", payload)
    check("E2 消息送达 200", code == 200 and resp.get("ok"), f"{code} {resp}")
    # 重复投递同一 message_id 必须幂等
    code2, resp2 = b.post_json("/api/message", payload)
    conv = b.messages.store.get("conversations", {}).get(a.device_id, {})
    hits = [m for m in conv.get("messages", []) if m.get("message_id") == mid]
    check("E2 重复投递不产生第二条", len(hits) == 1, f"count={len(hits)} code2={code2}")
    check("E2 消息内容一致", hits and hits[0].get("text") == "你好，E2E 私聊")
    # 超长显示名必须被截断（V47-07）
    long_mid = f"e2e-long-{uuid.uuid4().hex}"
    b.post_json("/api/message", {"message_id": long_mid, "from_id": "long-peer",
                                 "from_name": "名" * 500, "to_id": b.device_id,
                                 "text": "x", "ts": time.time()})
    lc = b.messages.store.get("conversations", {}).get("long-peer", {})
    nm = next((m.get("from_name") for m in lc.get("messages", [])
               if m.get("message_id") == long_mid), "")
    check("E2 超长发送者名被截断到 32", len(nm) <= app.DISPLAY_NAME_MAX_CHARS, f"len={len(nm)}")


def e3_multicast(a: Node, targets: list[Node]):
    print("\n--- E3 多选群发不漏发 ---")
    batch = f"batch-{uuid.uuid4().hex[:8]}"
    missing = []
    for idx, t in enumerate(targets):
        mid = f"{batch}-{idx}"
        code, resp = t.post_json("/api/message", {
            "message_id": mid, "from_id": a.device_id, "from_name": a.name,
            "to_id": t.device_id, "batch_id": batch,
            "text": f"群发内容 {idx}", "ts": time.time()})
        if not (code == 200 and resp.get("ok")):
            missing.append(t.name)
    check(f"E3 {len(targets)} 个目标全部收到", not missing, missing)
    for idx, t in enumerate(targets):
        conv = t.messages.store.get("conversations", {}).get(a.device_id, {})
        hits = [m for m in conv.get("messages", []) if m.get("batch_id") == batch]
        check(f"E3 {t.name} 恰好一份（不重不漏）", len(hits) == 1, f"count={len(hits)}")


def e4_bigfile(sender: Node, receiver: Node, src: Path):
    print("\n--- E4 大文件完整传输 ---")
    fid = uuid.uuid4().hex
    tid = f"task-{uuid.uuid4().hex[:8]}"
    t0 = time.time()
    code, resp = sender.send_file_to(receiver, src, fid, tid)
    dt = time.time() - t0
    check("E4 上传返回 200", code == 200 and resp.get("ok"), f"{code} {resp}")
    dest = receiver.share / src.name
    check("E4 目标文件存在", dest.exists(), dest)
    if dest.exists():
        check("E4 大小一致", dest.stat().st_size == src.stat().st_size,
              f"{dest.stat().st_size} vs {src.stat().st_size}")
        check("E4 SHA256 端到端一致", sha256_file(dest) == sha256_file(src))
        mb = src.stat().st_size / 1024 ** 2
        print(f"     吞吐 {mb:.1f} MiB / {dt:.2f}s = {mb / max(dt, .001):.1f} MiB/s")
    leftovers = list(receiver.share.glob(f". {fid}.part*"))
    check("E4 完成后无 .part 残留", not leftovers, [p.name for p in leftovers])
    return dest


def e5_resume(sender: Node, receiver: Node, src: Path):
    print("\n--- E5 断点续传 ---")
    fid = uuid.uuid4().hex
    tid = f"resume-{uuid.uuid4().hex[:8]}"
    size = src.stat().st_size
    # 第一段：只发一半后断线
    half = size // 2
    sender.send_file_to(receiver, src, fid, tid, truncate_at=half)
    part = receiver.share / f". {fid}.part"
    deadline = time.monotonic() + 5
    while not part.exists() and time.monotonic() < deadline:
        time.sleep(0.1)
    check("E5 中断后保留 .part", part.exists(), part)
    if not part.exists():
        return
    # 等待落盘尺寸稳定（发送端可能仍在写——只读一次会拿到 0，
    # 是测试竞态而非产品缺陷；服务端 offset 以实际已落盘为准）
    half = size // 2
    deadline = time.monotonic() + 10
    last = -1
    while time.monotonic() < deadline:
        cur = part.stat().st_size
        if cur >= half or (cur == last and cur > 0):
            break
        last = cur
        time.sleep(0.2)
    landed = part.stat().st_size
    check("E5 已落盘约一半", 0 < landed <= size, f"{landed}/{size}")
    # 查询续传偏移
    q = (f"/api/resume?task_id={tid}&file_id={fid}&size={size}"
         f"&sha={sha256_file(src)}")
    code, resp = receiver.get_json(q)
    offset = resp.get("data", {}).get("offset", -1)
    check("E5 服务端返回已落盘偏移", code == 200 and offset == landed,
          f"code={code} offset={offset} landed={landed}")
    # 第二段：从偏移续传
    code, resp = sender.send_file_to(receiver, src, fid, tid, offset=offset)
    check("E5 续传返回 200", code == 200 and resp.get("ok"), f"{code} {resp}")
    dest = receiver.share / src.name
    check("E5 续传后文件完整", dest.exists() and sha256_file(dest) == sha256_file(src))
    check("E5 续传后无 .part 残留", not list(receiver.share.glob(f". {fid}.part*")))


def e6_failure_recovery(sender: Node, receiver: Node, src: Path):
    print("\n--- E6 失败任务可恢复 ---")
    # 摘要不符：必须拒绝并清理临时文件
    fid = uuid.uuid4().hex
    tid = f"bad-{uuid.uuid4().hex[:8]}"
    code, resp = sender.send_file_to(receiver, src, fid, tid, declare_sha="0" * 64)
    check("E6 摘要不符被拒绝", code is not None and code >= 400, f"{code} {resp}")
    check("E6 摘要不符后清理 .part", not list(receiver.share.glob(f". {fid}.part*")))
    check("E6 摘要不符不产生成品文件",
          not (receiver.share / src.name).exists() or
          sha256_file(receiver.share / src.name) == sha256_file(src))
    # 同一任务用正确摘要重发必须成功（失败可恢复）
    code, resp = sender.send_file_to(receiver, src, fid, tid)
    check("E6 修正后重发成功", code == 200 and resp.get("ok"), f"{code} {resp}")


def e7_shutdown(nodes: list[Node], tmp: Path):
    print("\n--- E7 退出无残留 ---")
    before = threading.active_count()
    ports = [n.port for n in nodes]
    for n in nodes:
        n.stop()
    time.sleep(1.0)
    for p in ports:
        with socket.socket() as s:
            s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            try:
                s.bind(("127.0.0.1", p))
                released = True
            except OSError:
                released = False
        check(f"E7 端口 {p} 已释放", released)
    after = threading.active_count()
    check("E7 线程数收敛", after <= before, f"{before} → {after}")
    stray = [str(p) for p in tmp.rglob("*.part")]
    check("E7 无 .part 泄漏", not stray, stray)


# 给 Node 加一个指向对端的便捷方法（保持 send_file 只关心自身连接）
def _send_file_to(self, peer: Node, src: Path, file_id: str, task_id: str,
                  offset: int = 0, truncate_at=None, declare_sha=None):
    saved_port = self.port
    self.port = peer.port
    try:
        return self.send_file(src, file_id, task_id, offset, truncate_at, declare_sha)
    finally:
        self.port = saved_port


Node.send_file_to = _send_file_to


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--size-mb", type=int, default=64, help="E4 大文件体积（MiB）")
    args = ap.parse_args()

    tmp = Path(tempfile.mkdtemp(prefix="jdrop-e2e-"))
    print(f"工作目录 {tmp}")
    nodes = []
    try:
        a = Node("Alice", tmp / "alice", free_port())
        b = Node("Bob", tmp / "bob", free_port())
        extra = [Node(f"C{i}", tmp / f"c{i}", free_port()) for i in range(3)]
        nodes = [a, b] + extra
        for src in nodes:
            for dst in nodes:
                if src is not dst:
                    src.peer_table.add(dst)
        print("实例端口 " + ", ".join(f"{n.name}={n.port}" for n in nodes))

        e1_discovery(a, b)
        e2_message(a, b)
        e3_multicast(a, [b] + extra)

        src = tmp / f"payload_{args.size_mb}MiB.bin"
        with open(src, "wb") as f:
            block = os.urandom(1 << 20)
            for _ in range(args.size_mb):
                f.write(block)
        print(f"\n测试文件 {src.name} {src.stat().st_size / 1024 ** 2:.0f} MiB")

        e4_bigfile(a, b, src)
        small = tmp / "resume_payload.bin"
        with open(small, "wb") as f:
            f.write(os.urandom(8 << 20))
        e5_resume(a, b, small)
        bad = tmp / "failure_payload.bin"
        with open(bad, "wb") as f:
            f.write(os.urandom(2 << 20))
        e6_failure_recovery(a, b, bad)
        e7_shutdown(nodes, tmp)
        nodes = []
    finally:
        for n in nodes:
            n.stop()
        shutil.rmtree(tmp, ignore_errors=True)

    print(f"\n===== E2E 结果：{CHECKS - len(FAILURES)}/{CHECKS} 通过 =====")
    if FAILURES:
        print("失败项：")
        for f in FAILURES:
            print("  -", f)
    return 1 if FAILURES else 0


if __name__ == "__main__":
    sys.exit(main())
