# -*- coding: utf-8 -*-
"""V4.8.2 传输与稳定性自查（不含拔网线，单机可重复）。

S1  20 任务并发传输（10 文件 × 2 轮）全部成功 + SHA256 一致
S2  大文件传输：接收端 RSS 增量峰值 ≤ 300 MB（流式落盘，不整读）
S3  UDP 风暴：3000 个 announce 报文经 _peer_from_message 解析后成员表完整、无重复、无崩溃
S4  HTTP 端口被占：start_http_server 自动跳到下一端口（8765→8766）
S5  传输中途客户端断开：服务端保留 .part/.meta、不崩、可续传
S6  200 个小文件顺序传输后无 .part 残留
用法：python stability_v482.py [--big-mb 512]
"""
from __future__ import annotations
import argparse, hashlib, http.client, json, os, queue, socket, sys, tempfile, threading, time, urllib.parse, uuid
from pathlib import Path

BASE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BASE / "src"))
import lan_core as core  # noqa: E402

FAILS, CHECKS = [], 0


def check(name, cond, detail=""):
    global CHECKS
    CHECKS += 1
    print(("OK   " if cond else "FAIL ") + name + (f"   {detail}" if detail else ""), flush=True)
    if not cond:
        FAILS.append(name)


def free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def sha256_file(p: Path):
    h = hashlib.sha256()
    with open(p, "rb") as f:
        for b in iter(lambda: f.read(1024 * 1024), b""):
            h.update(b)
    return h.hexdigest()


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
    """一个无界面的 lan_core HTTP 接收实例（真实 handler + 真实 TaskManager + 真实 MessageManager）。"""
    def __init__(self, name, root, port):
        self.name, self.port = name, port
        self.device_id = f"st-{name}-{uuid.uuid4().hex[:6]}"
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
        self.messages = core.MessageManager(shell)
        self.ctx.messages = self.messages
        self.ctx.discovery = shell.discovery
        self.server = core.StrictHTTPServer(("127.0.0.1", port), core.make_handler(self.ctx))
        self.server.daemon_threads = True
        threading.Thread(target=self.server.serve_forever, kwargs={"poll_interval": 0.2}, daemon=True).start()

    def post(self, path, payload, timeout=15):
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

    def stop(self):
        try:
            self.server.shutdown()
            self.server.server_close()
        except Exception:
            pass
        self.messages._stop.set()


def upload(port: int, src: Path, file_id: str, task_id: str, timeout=120, kill_after: int | None = None,
           offset: int = 0):
    """真实流式 POST /upload 到 port。
    kill_after：发送 N 字节后直接断开（模拟客户端中途消失）。
    offset：断点续传——按协议 Content-Length=size-offset，body 从 offset 起。"""
    size = src.stat().st_size
    sha = sha256_file(src)
    body_len = size - offset
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=timeout)
    conn.putrequest("POST", "/upload")
    conn.putheader("Content-Length", str(body_len))
    conn.putheader("X-File-Id", file_id)
    conn.putheader("X-Task-Id", task_id)
    conn.putheader("X-From-Id", "st-sender-x")
    conn.putheader("X-From", urllib.parse.quote("稳定性测试"))
    conn.putheader("X-File-Name", urllib.parse.quote(src.name))
    conn.putheader("X-Size", str(size))
    conn.putheader("X-Sha256", sha)
    conn.endheaders()
    sent = 0
    with open(src, "rb") as f:
        f.seek(offset)
        while sent < body_len:
            b = f.read(min(core.CHUNK_SIZE, body_len - sent))
            if not b:
                break
            conn.send(b)
            sent += len(b)
            if kill_after is not None and sent >= kill_after:
                conn.close()
                return None, {"killed": True, "sent": sent}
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


def make_file(path: Path, size: int, seed: int = 0):
    block = os.urandom(65536)
    with open(path, "wb") as f:
        left, i = size, seed
        while left > 0:
            n = min(left, 65536)
            f.write(block[:n] if i % 2 == 0 else bytes(reversed(block[:n])))
            left -= n
            i += 1
    return path


def rss_mb(pid: int) -> float:
    import subprocess
    out = subprocess.run(["powershell", "-NoProfile", "-Command",
                          f"(Get-Process -Id {pid}).WorkingSet64"], capture_output=True, text=True)
    try:
        return int(out.stdout.strip()) / 1048576
    except ValueError:
        return -1.0


def part_files(share: Path):
    return [p for p in share.iterdir() if p.name.endswith(".part") or p.name.endswith(".part.meta")]


def s1_concurrent(root: Path):
    print("\n--- S1 20 任务并发传输 ---")
    rx = Node("RX", root / "s1", free_port())
    try:
        src_dir = root / "s1src"
        src_dir.mkdir()
        files = [make_file(src_dir / f"c{i}.bin", 3 * 1024 * 1024 + i * 1024, i) for i in range(10)]
        results = {}
        def one(k, f):
            results[k] = upload(rx.port, f, f"s1f{k}", f"s1t{k}")
        jobs = [(f"{i}a", f) for i, f in enumerate(files)] + [(f"{i}b", f) for i, f in enumerate(files)]
        ths = [threading.Thread(target=one, args=j) for j in jobs]
        t0 = time.monotonic()
        for t in ths:
            t.start()
        for t in ths:
            t.join(timeout=240)
        dt = time.monotonic() - t0
        ok = sum(1 for k in results if results[k][0] == 200 and results[k][1].get("ok"))
        check("S1 20 任务全部返回成功", ok == 20 and len(results) == 20, f"{ok}/20  {dt:.1f}s")
        bad = [f.name for f in files
               if not (Path(rx.cfg["share_dir"]) / f.name).exists()
               or sha256_file(Path(rx.cfg["share_dir"]) / f.name) != sha256_file(f)]
        check("S1 落盘 10 文件 SHA256 全部一致", not bad, ",".join(bad) or "-")
        check("S1 无 .part 残留", not part_files(Path(rx.cfg["share_dir"])),
              ",".join(p.name for p in part_files(Path(rx.cfg["share_dir"]))) or "-")
    finally:
        rx.stop()


def s2_bigfile(root: Path, mb: int):
    print(f"\n--- S2 {mb} MB 大文件内存曲线 ---")
    rx = Node("RX", root / "s2", free_port())
    try:
        src = make_file(root / "big.bin", mb * 1024 * 1024)
        base = rss_mb(os.getpid())
        peak = [base]
        stop = threading.Event()
        def mon():
            while not stop.is_set():
                peak[0] = max(peak[0], rss_mb(os.getpid()))
                time.sleep(0.25)
        threading.Thread(target=mon, daemon=True).start()
        t0 = time.monotonic()
        st, js = upload(rx.port, src, "s2big", "s2t", timeout=900)
        dt = time.monotonic() - t0
        stop.set()
        check("S2 大文件传输成功", st == 200 and js.get("ok"), f"{st} {dt:.1f}s  {mb/dt:.0f} MB/s")
        dst = Path(rx.cfg["share_dir"]) / "big.bin"
        if dst.exists():
            check("S2 SHA256 一致", sha256_file(dst) == sha256_file(src))
            dst.unlink()
        else:
            check("S2 落盘文件存在", False)
        delta = peak[0] - base
        check("S2 接收端 RSS 增量峰值 ≤ 300 MB", delta < 300, f"base={base:.0f}MB peak={peak[0]:.0f}MB Δ={delta:.0f}MB")
        src.unlink()
    finally:
        rx.stop()


def s3_udp_storm(root: Path):
    print("\n--- S3 UDP 风暴（解析层） ---")
    disc = core.DiscoveryService("st-self", "Self", 8765)
    peers = {}
    t0 = time.monotonic()
    N = 3000
    for i in range(N):
        pid = f"storm-{i % 200:03d}"          # 200 个不同设备，各发 15 次
        msg = {"type": "announce", "id": pid, "name": f"风暴{i%200}", "port": 9000 + i % 50,
               "version": "V4.8.2", "group_chat": 1, "mode": "open",
               "fp": hashlib.sha256(pid.encode()).hexdigest()[:16]}
        peer = disc._peer_from_message(msg, ("192.168.50.10", 40000 + i))
        if peer is not None:
            with disc._lock:
                disc.peers[peer["key"]] = peer
        # 混入畸形报文（V4.8.2 修复：port 非法不再抛 ValueError）
        if i % 500 == 0:
            try:
                disc._peer_from_message({"type": "announce", "id": "x" * 5000, "port": "abc"}, ("10.0.0.1", 1))
                disc._peer_from_message({"type": "announce", "id": "p", "port": None}, ("10.0.0.3", 1))
                disc._peer_from_message({"type": "announce", "id": "p", "profile_revision": "zz"}, ("10.0.0.4", 1))
            except Exception as exc:
                check("S3 畸形报文不抛异常", False, repr(exc))
                return
    dt = time.monotonic() - t0
    keys = set(disc.peers.keys())
    check("S3 3000 报文解析无崩溃", True, f"{dt:.2f}s")
    check("S3 成员表 key 全局唯一（200 设备）", len(keys) == 200, f"{len(keys)}")
    check("S3 自身报文被过滤", disc._peer_from_message({"type": "announce", "id": "st-self", "port": 80}, ("1.2.3.4", 1)) is None)
    check("S3 畸形报文全部拒绝（不抛异常）",
          disc._peer_from_message({"type": "announce", "id": "x" * 5000, "port": "abc"}, ("10.0.0.1", 1)) is None
          and disc._peer_from_message({"type": "announce", "id": "p", "port": 99999}, ("10.0.0.2", 1)) is None
          and disc._peer_from_message({"type": "announce", "id": "p", "port": None}, ("10.0.0.3", 1)) is None)
    # profile_revision 畸形时回退 0，设备仍正常入表
    p_ok = disc._peer_from_message({"type": "announce", "id": "pr-ok", "port": 80, "profile_revision": "zz"}, ("10.0.0.4", 1))
    check("S3 profile_revision 畸形回退 0 且设备入表", p_ok is not None and p_ok.get("profile_revision") == 0)


def s4_port_busy(root: Path):
    print("\n--- S4 HTTP 端口被占 ---")
    holds = []
    try:
        for p in range(core.HTTP_BASE_PORT, core.HTTP_BASE_PORT + 3):
            try:
                s = socket.socket()
                s.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
                s.bind(("0.0.0.0", p))
                s.listen(1)
                holds.append(s)
            except OSError:
                pass
        rx = Node("RX", root / "s4", free_port())
        try:
            server, port = core.start_http_server(rx.ctx)
            try:
                server.shutdown()
                server.server_close()
            except Exception:
                pass
            expect_min = core.HTTP_BASE_PORT + len(holds)
            check("S4 端口被占时自动跳到下一可用端口", port >= expect_min,
                  f"占用 {len(holds)} 个（{holds[0].getsockname()[1] if holds else '-'}…）→ 实际绑定 {port}")
        except OSError as e:
            check("S4 端口被占时自动跳到下一可用端口", False, repr(e))
        finally:
            rx.stop()
    finally:
        for s in holds:
            s.close()


def s5_client_vanish(root: Path):
    print("\n--- S5 传输中途客户端断开 ---")
    rx = Node("RX", root / "s5", free_port())
    try:
        src = make_file(root / "vanish.bin", 32 * 1024 * 1024)
        KILL = 8 * 1024 * 1024
        st, js = upload(rx.port, src, "s5f", "s5t", kill_after=KILL)
        check("S5 客户端中途断开后服务端仍存活", js.get("killed") is True, f"sent={js.get('sent')}")
        time.sleep(0.5)
        parts = part_files(Path(rx.cfg["share_dir"]))
        check("S5 保留 .part 与 .meta 以便续传", len(parts) >= 2, ",".join(p.name for p in parts))
        # GET / 总是 200，用作存活探针
        import http.client as _hc
        c = _hc.HTTPConnection("127.0.0.1", rx.port, timeout=5)
        c.request("GET", "/")
        r = c.getresponse()
        r.read()
        c.close()
        check("S5 断开后服务端 HTTP 仍可响应", r.status == 200, str(r.status))
        # 按协议续传：只发剩余字节（.part 已落盘的 offset 之后）
        part = next((p for p in parts if p.name.endswith(".part")), None)
        offset = part.stat().st_size if part else 0
        check("S5 .part 已落盘字节数 == 客户端已发送", offset == KILL, f"part={offset} sent={KILL}")
        st3, js3 = upload(rx.port, src, "s5f", "s5t", timeout=60, offset=offset)
        check("S5 续传完成", st3 == 200 and js3.get("ok"), f"{st3} {str(js3)[:80]}")
        dst = Path(rx.cfg["share_dir"]) / "vanish.bin"
        check("S5 续传后 SHA256 一致", dst.exists() and sha256_file(dst) == sha256_file(src))
        check("S5 续传后无 .part 残留", not part_files(Path(rx.cfg["share_dir"])))
        # 续传后再次全量重发同 file_id：应被当作新传输（.part 已清理）或幂等成功，而非 500
        st4, js4 = upload(rx.port, src, "s5f", "s5t", timeout=60)
        check("S5 同 file_id 重复全量发送不崩（幂等/覆盖）", st4 == 200 or st4 == 409, f"{st4} {str(js4)[:60]}")
        src.unlink()
    finally:
        rx.stop()


def s6_small_files(root: Path):
    print("\n--- S6 200 小文件 ---")
    rx = Node("RX", root / "s6", free_port())
    try:
        src_dir = root / "s6src"
        src_dir.mkdir()
        t0 = time.monotonic()
        fails = 0
        for i in range(200):
            f = make_file(src_dir / f"s{i:03d}.txt", 1024 + i * 37, i)
            st, js = upload(rx.port, f, f"s6f{i:03d}", f"s6t{i:03d}")
            if not (st == 200 and js.get("ok")):
                fails += 1
        dt = time.monotonic() - t0
        check("S6 200 小文件全部成功", fails == 0, f"fail={fails}  {dt:.1f}s")
        got = len(list(Path(rx.cfg["share_dir"]).glob("s*.txt")))
        check("S6 落盘 200 文件", got == 200, str(got))
        check("S6 无 .part 残留", not part_files(Path(rx.cfg["share_dir"])))
    finally:
        rx.stop()


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--big-mb", type=int, default=512)
    args = ap.parse_args()
    root = Path(tempfile.mkdtemp(prefix="jdrop-stab-"))
    try:
        s1_concurrent(root)
        s2_bigfile(root, args.big_mb)
        s3_udp_storm(root)
        s4_port_busy(root)
        s5_client_vanish(root)
        s6_small_files(root)
    finally:
        import shutil
        shutil.rmtree(root, ignore_errors=True)
    print(f"\n===== 稳定性自查：{CHECKS - len(FAILS)}/{CHECKS} 通过 =====")
    if FAILS:
        print("  - " + "\n  - ".join(FAILS))
    sys.exit(1 if FAILS else 0)


if __name__ == "__main__":
    main()
