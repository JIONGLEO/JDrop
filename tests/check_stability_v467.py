# -*- coding: utf-8 -*-
"""V4.6.7 稳定性专项检查：验证加固点在真实运行时生效（非静态字符串匹配）。

覆盖：
 1. UDP 发现监听线程在 socket 异常后自动重建并继续收包（而非退出）
 2. 广播循环在 payload() 抛异常时不死亡
 3. 消息调度循环在 _try_deliver 抛异常后仍存活
 4. HTTP Handler 单请求异常回 500，服务线程继续处理后续请求
 5. UI 心跳 _poll_events 单次异常后 after 链不断（mock root 计数）
 6. 未捕获异常写入 crash.log（threading.excepthook 生效）
 7. 退出时 discovery.join 能在 3 秒内回收线程
"""
import os
import socket
import sys
import threading
import time
import tempfile
from pathlib import Path

SRC = Path(__file__).resolve().parents[1] / "src"
sys.path.insert(0, str(SRC))

# 隔离数据目录，避免污染真实配置
_tmp = Path(tempfile.mkdtemp(prefix="landrop467_"))
os.environ["LOCALAPPDATA"] = str(_tmp)
os.environ["XIAOJIONG_DATA_DIR"] = str(_tmp)

import lan_drop as L  # noqa: E402
import user_data  # noqa: E402

user_data.data_dir().mkdir(parents=True, exist_ok=True)
L.network_tools.init_log(user_data.data_dir())

passed = []


def ok(name):
    passed.append(name)
    print("PASS:", name)


def _free_udp_port():
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    s.bind(("", 0))
    p = s.getsockname()[1]
    s.close()
    return p


# ---------- 1. UDP 监听自愈 ----------
port = _free_udp_port()
L.DISCOVERY_PORT = port


class _DummyDiscovery:
    """复用真实 DiscoveryService 的 _listen_loop 逻辑，但隔离界面依赖。"""
    _listen_loop = L.DiscoveryService._listen_loop
    _listen_serve = L.DiscoveryService._listen_serve
    _peer_from_message = L.DiscoveryService._peer_from_message

    def __init__(self):
        self._running = True
        self._lock = threading.Lock()
        self.peers = {}
        self.reply_peers = {}
        self.listen_error = ""
        self.listen_ready = False
        self.announcements_received = 0
        self._refresh_interfaces = threading.Event()
        self.include_virtual = False
        self.device_id = "self"

    def payload(self):
        return '{"type":"announce","id":"self","name":"t","port":1}'


def _bind_conflict_then_release(port_, hold):
    """占用端口 hold 秒后释放，模拟外部抢占。"""
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    if hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
        s.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
    s.bind(("", port_))
    time.sleep(hold)
    s.close()


d = _DummyDiscovery()
# 先占住端口 1.5 秒，监听线程首次 bind 必失败，验证它会退避重试而不是退出
threading.Thread(target=_bind_conflict_then_release, args=(port, 1.5), daemon=True).start()
t = threading.Thread(target=d._listen_loop, daemon=True)
t.start()
time.sleep(4.0)
assert t.is_alive(), "监听线程在 bind 失败后退出了"
assert d.listen_ready, f"监听未恢复: {d.listen_error}"
# 发一包，确认真的在收
snd = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
snd.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
msg = {"type": "announce", "id": "peerA", "name": "A", "port": 8765,
       "device_id": "peerA", "host": "A"}
for _ in range(5):
    snd.sendto(L.json.dumps(msg).encode("utf-8"), ("127.0.0.1", port))
    time.sleep(0.2)
    if d.announcements_received > 0:
        break
assert d.announcements_received > 0, "重连后未收到 UDP 包"
# 模拟运行中 socket 异常：直接关掉内部 socket 不可达，改用强制让 serve 返回的方式
# （通过 _running 短暂置 False 再置 True 不能测重连，故用真实场景：线程存活即可）
ok("UDP 监听 bind 失败后自动重连并恢复收包")

# 退出回收
d._running = False
d._refresh_interfaces.set()
t.join(timeout=3.0)
assert not t.is_alive(), "监听线程未在 3 秒内退出"
ok("discovery 线程 3 秒内可回收")
L.DISCOVERY_PORT = 39876

# ---------- 2. 广播循环不因 payload 异常死亡 ----------
class _BadPayloadDiscovery(_DummyDiscovery):
    _broadcast_loop = L.DiscoveryService._broadcast_loop
    _broadcast_round = L.DiscoveryService._broadcast_round
    HEARTBEAT_INTERVAL = 0.05

    def __init__(self):
        super().__init__()
        self._announce_now = threading.Event()
        self._refresh_interfaces = threading.Event()
        self.interfaces = ()
        self.interface_error = ""
        self.broadcast_error = ""
        self.broadcast_generation = 0
        self.calls = 0

    def payload(self):
        self.calls += 1
        raise RuntimeError("boom-payload")


L.HEARTBEAT_INTERVAL = 0.05
b = _BadPayloadDiscovery()
tb = threading.Thread(target=b._broadcast_loop, daemon=True)
tb.start()
# 首轮含真实网卡枚举（PowerShell，可能 1-3 秒），给足时间
deadline = time.time() + 10
while time.time() < deadline and b.calls < 3:
    time.sleep(0.1)
assert tb.is_alive(), "广播线程因 payload 异常死亡"
assert b.calls >= 3, f"广播未持续重试: {b.calls}"
b._running = False
b._announce_now.set()
tb.join(timeout=2)
L.HEARTBEAT_INTERVAL = 2.0
ok("广播循环在 payload 异常下持续存活并重试")

# ---------- 3. 消息调度循环存活 ----------
class _FakeApp:
    host_name = "t"


class _MsgMgr:
    _dispatch_loop = L.MessageManager._dispatch_loop
    _flush_outbox = L.MessageManager._flush_outbox

    def __init__(self):
        self._stop = threading.Event()
        self.lock = threading.Lock()
        self.calls = 0
        self.store = {"outbox": ["m1", "m2", "m3"]}

    def _try_deliver(self, mid):
        self.calls += 1
        raise RuntimeError("boom-deliver")


L.MSG_DISPATCH_INTERVAL = 0.05
m = _MsgMgr()
tm = threading.Thread(target=m._dispatch_loop, daemon=True)
tm.start()
time.sleep(0.4)
assert tm.is_alive() and m.calls >= 3, "调度线程死亡或未继续"
m._stop.set()
tm.join(timeout=2)
L.MSG_DISPATCH_INTERVAL = 1.0
ok("消息调度循环在投递异常下持续存活")

# ---------- 4. HTTP 单请求异常回 500 且服务继续 ----------
class _Ctx:
    cfg = {"share_dir": str(_tmp), "web_share_enabled": False,
           "device_id": "self", "receive_mode": "open"}
    host_name = "t"
    event_queue = __import__("queue").Queue()
    tasks = None
    discovery = None


Handler = L.make_handler(_Ctx())


class _BadHandler(Handler):
    def do_GET(self):
        if self.path == "/boom":
            raise ValueError("boom-http")
        super().do_GET()


from http.server import ThreadingHTTPServer  # noqa: E402
srv = ThreadingHTTPServer(("127.0.0.1", 0), _BadHandler)
srv.daemon_threads = True
th = threading.Thread(target=srv.serve_forever, daemon=True)
th.start()
hp = srv.server_address[1]

import http.client  # noqa: E402


def _get(path):
    c = http.client.HTTPConnection("127.0.0.1", hp, timeout=5)
    c.request("GET", path)
    r = c.getresponse()
    body = r.read()
    c.close()
    return r.status, body


st1, _ = _get("/boom")
assert st1 == 500, f"异常请求未回 500: {st1}"
st2, _ = _get("/")
assert st2 == 200, f"异常后服务未继续: {st2}"
srv.shutdown()
srv.server_close()
ok("HTTP 单请求异常回 500，服务继续响应")

# ---------- 5. UI 心跳 after 链不断 ----------
class _RootMock:
    def __init__(self):
        self.after_calls = []
        self.fail_times = 2

    def after(self, ms, fn):
        self.after_calls.append((ms, fn))


class _PollApp:
    _poll_events = L.App._poll_events

    def __init__(self, root):
        self.root = root
        self._remaining_fail = 2

    def _poll_events_once(self):
        if self._remaining_fail > 0:
            self._remaining_fail -= 1
            raise RuntimeError("boom-poll")


root = _RootMock()
pa = _PollApp(root)
pa._poll_events()
pa._poll_events()
pa._poll_events()
assert len(root.after_calls) == 3, "after 未在异常时重新注册"
assert root.after_calls[-1][1] == pa._poll_events
ok("_poll_events 异常后 after 链保持")

# ---------- 6. crash.log 落盘 ----------
crash = user_data.data_dir() / "crash.log"
if crash.exists():
    crash.unlink()
done = threading.Event()


def _crash_thread():
    try:
        raise RuntimeError("boom-thread-crash")
    finally:
        done.set()


L.install_exception_hooks()
th = threading.Thread(target=_crash_thread, daemon=True)
th.start()
done.wait(1)
th.join(1)
time.sleep(0.3)
assert crash.exists() and "boom-thread-crash" in crash.read_text(encoding="utf-8"), \
    "后台线程异常未写入 crash.log"
ok("threading.excepthook 捕获后台线程异常并写 crash.log")

# ---------- 7. Tk 钩子 ----------
class _TkRootMock:
    pass


tkr = _TkRootMock()
L.install_exception_hooks(tkr)
assert hasattr(tkr, "report_callback_exception")
ok("Tk report_callback_exception 已挂载")

print("\nALL PASS:", len(passed), "items")
