# -*- coding: utf-8 -*-
"""V4.8.3 验收：手机网页互传安全 / 分块续传 / 三态策略 / 版本平台 / 更新链路 / 启动器。

M1  接入码：错码 403 / 正确兑换 / 单次使用 / 过期失效 / 爆破限流
M2  网络范围：公网 IP 判定拒绝；总开关关闭全部拒绝
M3  凭证：无 token 403；断开后旧 token 立即 403；凭证绑定 IP
M4  文件权限：仅本会话发件箱可下载；他会话 token 403；非法 id 400；Range 续传
M5  上传 open：分块流式落盘 + SHA256 一致 + 台账
M6  断线恢复：中断后 status offset 正确，续传完成 SHA256 一致
M7  三态策略：ask 未审批 pending 不落盘 → 审批后续传；拒绝 → denied；conditional 超限走申请
M8  大文件内存：64MB 分块上传 RSS 增量 < 16MB
M9  路径安全：../ 文件名 / 非法 upload_id 拒绝
P1  发现协议：payload 含 platform；旧版报文无 platform 不崩溃
U1  版本比较 / 检测事件（mock API）
U2  下载 + SHA256 校验（本地 HTTP 资产）；哈希不符拒绝
L1  启动器覆盖更新：等待退出 / 覆盖 / sha 复核 / pending 补完
用法：py -3.13 tests/mobile_web_v483.py
"""
from __future__ import annotations

import ctypes
import hashlib
import http.client
import json
import os
import queue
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
import lan_core as core  # noqa: E402
import mobile_web  # noqa: E402
import update_checker  # noqa: E402
import launcher  # noqa: E402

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


def req(port, method, path, body=None, headers=None, raw=False):
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=30)
    h = dict(headers or {})
    data = None
    if body is not None:
        if raw:
            data = body
        else:
            data = json.dumps(body).encode("utf-8")
            h.setdefault("Content-Type", "application/json")
        h["Content-Length"] = str(len(data))
    conn.request(method, path, body=data, headers=h)
    resp = conn.getresponse()
    payload = resp.read()
    conn.close()
    try:
        return resp.status, json.loads(payload.decode("utf-8")), dict(resp.getheaders())
    except Exception:
        return resp.status, payload, dict(resp.getheaders())


def rss_mb():
    class PMC(ctypes.Structure):
        _fields_ = [("cb", ctypes.c_ulong), ("PageFaultCount", ctypes.c_ulong),
                  ("PeakWorkingSetSize", ctypes.c_size_t), ("WorkingSetSize", ctypes.c_size_t),
                  ("QuotaPeakPagedPoolUsage", ctypes.c_size_t), ("QuotaPagedPoolUsage", ctypes.c_size_t),
                  ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t), ("QuotaNonPagedPoolUsage", ctypes.c_size_t),
                  ("PagefileUsage", ctypes.c_size_t), ("PeakPagefileUsage", ctypes.c_size_t)]
    pmc = PMC()
    pmc.cb = ctypes.sizeof(PMC)
    h = ctypes.c_void_p(ctypes.windll.kernel32.GetCurrentProcess())
    ctypes.windll.psapi.GetProcessMemoryInfo(h, ctypes.byref(pmc), pmc.cb)
    return pmc.WorkingSetSize / (1024 * 1024)


class Node:
    def __init__(self, root: Path, mode=core.POLICY_OPEN):
        self.device_id = "t-" + uuid.uuid4().hex[:8]
        (root / "share").mkdir(parents=True, exist_ok=True)
        self.cfg = {"device_id": self.device_id, "share_dir": str(root / "share"),
                    "receive_mode": mode, "archive_by_category": False,
                    "web_share_enabled": False, "mobile_web_enabled": True,
                    "trusted_devices": {}, "notes": {}, "quota_threshold_mb": 1}
        self.event_queue = queue.Queue()
        self.host_name = "测试主机"
        self.quota = core.QuotaManager(self.cfg, path=root / "quota.json")
        self.tasks = core.TaskManager(self.event_queue)
        self.mobile = mobile_web.MobileWebManager(self)
        self.server, self.port = core.start_http_server(self)


def main():
    tmp = Path(tempfile.mkdtemp(prefix="jdrop483_"))
    # 数据隔离：全部台账重定向到临时目录
    core.RECV_RECORDS_PATH = tmp / "recv.json"
    core.REQUESTS_PATH = tmp / "requests.json"
    core.GRANTS_PATH = tmp / "grants.json"
    core.CONFIG_PATH = tmp / "config.json"
    mobile_web.SESSIONS_PATH = tmp / "sessions.json"

    node = Node(tmp / "n1")
    port = node.port
    mgr = node.mobile

    # ---------- M1 接入码 ----------
    info = mgr.new_pair_code()
    s, d, _ = req(port, "POST", "/api/m/pair", {"code": "wrong-code", "device_name": "X"})
    check("M1 错码拒绝", s == 403)
    s, d, _ = req(port, "POST", "/api/m/pair", {"code": info["code"], "device_name": "我的iPhone"})
    check("M1 正确兑换", s == 200 and d["data"].get("token"), str(s))
    tok = d["data"]["token"]
    sid = d["data"]["session_id"]
    check("M1 宿主信息", d["data"]["host"]["version"] == core.APP_VERSION
          and d["data"]["host"]["platform"] == core.APP_PLATFORM)
    s, d, _ = req(port, "POST", "/api/m/pair", {"code": info["code"], "device_name": "again"})
    check("M1 单次使用", s == 403)
    info2 = mgr.new_pair_code()
    mgr.pair_expires = time.time() - 1
    s, d, _ = req(port, "POST", "/api/m/pair", {"code": info2["code"], "device_name": "late"})
    check("M1 过期拒绝", s == 403)

    # ---------- M2 网络范围 / 总开关 ----------
    check("M2 公网判定", not mobile_web._is_private_ip("8.8.8.8")
          and mobile_web._is_private_ip("192.168.1.5")
          and mobile_web._is_private_ip("10.0.0.2")
          and mobile_web._is_private_ip("127.0.0.1"))
    node.cfg["mobile_web_enabled"] = False
    s, d, _ = req(port, "GET", "/api/m/info", headers={"X-M-Token": tok})
    check("M2 总开关关闭拒绝", s == 403)
    node.cfg["mobile_web_enabled"] = True

    # ---------- M3 凭证 ----------
    s, d, _ = req(port, "GET", "/api/m/files")
    check("M3 无凭证拒绝", s == 403)
    s, d, _ = req(port, "GET", "/api/m/info", headers={"X-M-Token": tok})
    check("M3 凭证有效", s == 200 and d["data"]["policy"] == "open")

    # ---------- M4 文件权限 + Range ----------
    f1 = tmp / "发给手机.bin"
    f1.write_bytes(os.urandom(300 * 1024))
    ok, msg, n = mgr.push_files(sid, [str(f1)])
    check("M4 推送成功", ok and n == 1)
    s, d, _ = req(port, "GET", "/api/m/files", headers={"X-M-Token": tok})
    fid = d["data"]["files"][0]["id"]
    check("M4 列表可见", s == 200 and len(d["data"]["files"]) == 1)
    s, payload, hdrs = req(port, "GET", f"/api/m/download?id={fid}&token={tok}")
    check("M4 下载完整", s == 200 and payload == f1.read_bytes())
    s, payload, hdrs = req(port, "GET", f"/api/m/download?id={fid}&token={tok}",
                           headers={"Range": "bytes=100000-"})
    check("M4 Range 续传", s == 206 and payload == f1.read_bytes()[100000:]
          and hdrs.get("Content-Range", "").startswith("bytes 100000-"))
    # 第二个会话不能下载别人的文件
    info3 = mgr.new_pair_code()
    s, d, _ = req(port, "POST", "/api/m/pair", {"code": info3["code"], "device_name": "另一台"})
    tok2 = d["data"]["token"]
    s, d, _ = req(port, "GET", f"/api/m/download?id={fid}&token={tok2}")
    check("M4 跨会话拒绝", s == 403)
    s, d, _ = req(port, "GET", "/api/m/download?id=..%2Fevil&token=" + tok)
    check("M4 非法 id 拒绝", s in (400, 403))

    # ---------- M5 上传 open ----------
    data = os.urandom(9 * 1024 * 1024 + 777)
    sha = hashlib.sha256(data).hexdigest()
    s, d, _ = req(port, "POST", "/api/m/upload/init",
                  {"name": "手机视频.mp4", "size": len(data)}, {"X-M-Token": tok})
    uid = d["data"]["upload_id"]
    check("M5 init open 直收", s == 200 and d["data"]["state"] == "receiving")
    off = 0
    CH = 4 * 1024 * 1024
    while off < len(data):
        chunk = data[off:off + CH]
        s, d, _ = req(port, "POST", f"/api/m/upload/chunk?upload_id={uid}&offset={off}",
                      chunk, {"X-M-Token": tok, "Content-Type": "application/octet-stream"}, raw=True)
        assert s == 200, (s, d)
        off = d["data"]["offset"]
    s, d, _ = req(port, "POST", "/api/m/upload/finish", {"upload_id": uid}, {"X-M-Token": tok})
    check("M5 finish 成功", s == 200 and d["data"]["sha256"] == sha)
    saved = Path(node.cfg["share_dir"]) / d["data"]["name"]
    check("M5 落盘一致", saved.is_file() and hashlib.sha256(saved.read_bytes()).hexdigest() == sha)
    check("M5 台账写入", uid in core.load_json(core.RECV_RECORDS_PATH, {}))
    check("M5 无 .part 残留", not list(Path(node.cfg["share_dir"]).glob(".*.part")))

    # ---------- M6 断线恢复 ----------
    data2 = os.urandom(10 * 1024 * 1024 + 31)
    sha2 = hashlib.sha256(data2).hexdigest()
    s, d, _ = req(port, "POST", "/api/m/upload/init",
                  {"name": "中断文件.bin", "size": len(data2)}, {"X-M-Token": tok})
    uid2 = d["data"]["upload_id"]
    s, d, _ = req(port, "POST", f"/api/m/upload/chunk?upload_id={uid2}&offset=0",
                  data2[:CH], {"X-M-Token": tok}, raw=True)
    check("M6 首片成功", s == 200 and d["data"]["offset"] == CH)
    # 模拟中断后查询
    s, d, _ = req(port, "GET", f"/api/m/upload/status?upload_id={uid2}", headers={"X-M-Token": tok})
    check("M6 status offset", s == 200 and d["data"]["offset"] == CH)
    # 重复分片幂等
    s, d, _ = req(port, "POST", f"/api/m/upload/chunk?upload_id={uid2}&offset=0",
                  data2[:CH], {"X-M-Token": tok}, raw=True)
    check("M6 重复分片幂等", s == 200 and d["data"].get("duplicate"))
    off = CH
    while off < len(data2):
        chunk = data2[off:off + CH]
        s, d, _ = req(port, "POST", f"/api/m/upload/chunk?upload_id={uid2}&offset={off}",
                      chunk, {"X-M-Token": tok}, raw=True)
        assert s == 200, (s, d)
        off = d["data"]["offset"]
    s, d, _ = req(port, "POST", "/api/m/upload/finish", {"upload_id": uid2}, {"X-M-Token": tok})
    check("M6 续传 SHA 一致", s == 200 and d["data"]["sha256"] == sha2)

    # ---------- M9 路径安全 ----------
    s, d, _ = req(port, "POST", "/api/m/upload/init",
                  {"name": "../evil.txt", "size": 100}, {"X-M-Token": tok})
    check("M9 穿越文件名拒绝", s == 400)
    s, d, _ = req(port, "POST", "/api/m/upload/chunk?upload_id=..%2Fevil&offset=0",
                  b"x", {"X-M-Token": tok}, raw=True)
    check("M9 非法 upload_id 拒绝", s in (400, 403))

    # ---------- M7 三态策略（ask 节点） ----------
    node2 = Node(tmp / "n2", mode=core.POLICY_ASK)
    p2 = node2.port
    i = node2.mobile.new_pair_code()
    s, d, _ = req(p2, "POST", "/api/m/pair", {"code": i["code"], "device_name": "询问机"})
    tk = d["data"]["token"]
    blob = os.urandom(2 * 1024 * 1024 + 5)
    s, d, _ = req(p2, "POST", "/api/m/upload/init",
                  {"name": "需审批.bin", "size": len(blob)}, {"X-M-Token": tk})
    uid3 = d["data"]["upload_id"]
    check("M7 ask → pending", s == 200 and d["data"]["state"] == "pending")
    s, d, _ = req(p2, "POST", f"/api/m/upload/chunk?upload_id={uid3}&offset=0",
                  blob, {"X-M-Token": tk}, raw=True)
    check("M7 未审批不落盘", s == 409 and not list(Path(node2.cfg["share_dir"]).glob(".*.part")))
    check("M7 申请入台账", any(r.get("task_id") == uid3 for r in core.load_requests()))
    # 模拟桌面同意：create_grant + 标记已允许（与 qt_pages_message._allow_request 相同）
    reqs = core.load_requests()
    r = next(x for x in reqs if x["task_id"] == uid3)
    core.create_grant(uid3, r["from_id"], node2.device_id, r["files"])
    for x in reqs:
        if x["task_id"] == uid3:
            x["state"] = "已允许"
    core.save_requests(reqs)
    s, d, _ = req(p2, "GET", f"/api/m/upload/status?upload_id={uid3}", headers={"X-M-Token": tk})
    check("M7 审批后 receiving", s == 200 and d["data"]["state"] == "receiving")
    s, d, _ = req(p2, "POST", f"/api/m/upload/chunk?upload_id={uid3}&offset=0",
                  blob, {"X-M-Token": tk}, raw=True)
    check("M7 审批后传输", s == 200)
    s, d, _ = req(p2, "POST", "/api/m/upload/finish", {"upload_id": uid3}, {"X-M-Token": tk})
    check("M7 完成", s == 200 and d["data"]["sha256"] == hashlib.sha256(blob).hexdigest())
    # 拒绝路径
    s, d, _ = req(p2, "POST", "/api/m/upload/init",
                  {"name": "被拒.bin", "size": 1000}, {"X-M-Token": tk})
    uid4 = d["data"]["upload_id"]
    reqs = core.load_requests()
    for x in reqs:
        if x["task_id"] == uid4:
            x["state"] = "已拒绝"
    core.save_requests(reqs)
    s, d, _ = req(p2, "GET", f"/api/m/upload/status?upload_id={uid4}", headers={"X-M-Token": tk})
    check("M7 拒绝 → denied", d["data"]["state"] == "denied")

    # ---------- M7 conditional 超限 ----------
    node3 = Node(tmp / "n3", mode=core.POLICY_CONDITIONAL)
    node3.cfg["quota_threshold_mb"] = 1
    node3.quota = core.QuotaManager(node3.cfg, path=tmp / "n3" / "quota.json")
    p3 = node3.port
    i = node3.mobile.new_pair_code()
    s, d, _ = req(p3, "POST", "/api/m/pair", {"code": i["code"], "device_name": "条件机"})
    tk3 = d["data"]["token"]
    s, d, _ = req(p3, "POST", "/api/m/upload/init",
                  {"name": "小.bin", "size": 512 * 1024}, {"X-M-Token": tk3})
    check("M7 conditional 未超直收", d["data"]["state"] == "receiving")
    s, d, _ = req(p3, "POST", "/api/m/upload/init",
                  {"name": "大.bin", "size": 4 * 1024 * 1024}, {"X-M-Token": tk3})
    check("M7 conditional 超限申请", d["data"]["state"] == "pending")

    # ---------- M8 大文件内存 ----------
    big = 64 * 1024 * 1024
    base_rss = rss_mb()
    s, d, _ = req(port, "POST", "/api/m/upload/init",
                  {"name": "大文件.bin", "size": big}, {"X-M-Token": tok})
    uid5 = d["data"]["upload_id"]
    peak = base_rss
    off = 0
    block = os.urandom(CH)
    h = hashlib.sha256()
    while off < big:
        n = min(CH, big - off)
        piece = block[:n]
        h.update(piece)
        s, d, _ = req(port, "POST", f"/api/m/upload/chunk?upload_id={uid5}&offset={off}",
                      piece, {"X-M-Token": tok}, raw=True)
        assert s == 200, (s, d)
        off = d["data"]["offset"]
        peak = max(peak, rss_mb())
    s, d, _ = req(port, "POST", "/api/m/upload/finish", {"upload_id": uid5}, {"X-M-Token": tok})
    check("M8 64MB 完成", s == 200 and d["data"]["sha256"] == h.hexdigest())
    check("M8 RSS 增量 < 16MB", peak - base_rss < 16, f"delta={peak - base_rss:.1f}MB")

    # ---------- M3 断开 ----------
    mgr.revoke(sid)
    s, d, _ = req(port, "GET", "/api/m/info", headers={"X-M-Token": tok})
    check("M3 断开后旧凭证失效", s == 403)

    # ---------- P1 平台字段 ----------
    disc = core.DiscoveryService("devA", "A", 8765)
    payload = json.loads(disc.payload().decode("utf-8"))
    check("P1 payload 含 platform", payload.get("platform") == core.APP_PLATFORM
          and payload.get("version") == core.APP_VERSION)
    legacy = {"type": "announce", "id": "old-dev", "name": "旧版", "port": 8765, "version": "V4.8.2"}
    peer = disc._peer_from_message(legacy, ("192.168.1.9", 39876))
    check("P1 旧版无 platform 兼容", peer is not None and peer["platform"] == ""
          and peer["version"] == "V4.8.2")
    modern = dict(legacy, id="new-dev", platform="macos", version="V4.8.3")
    peer = disc._peer_from_message(modern, ("192.168.1.10", 39876))
    check("P1 新版 platform 解析", peer["platform"] == "macos")

    # ---------- U1 版本比较 / 检测 ----------
    check("U1 版本比较", update_checker.is_newer("v4.8.4", "V4.8.3")
          and not update_checker.is_newer("v4.8.3", "V4.8.3")
          and not update_checker.is_newer("v4.8.2", "V4.8.3")
          and update_checker.is_newer("v4.9.0"))
    evq = queue.Queue()
    uctx = type("C", (), {})()
    uctx.event_queue = evq
    checker = update_checker.UpdateChecker(uctx)
    fixture = {"tag_name": "v4.8.4", "body": "测试更新说明",
               "assets": [{"name": "JDrop.exe", "browser_download_url": "http://127.0.0.1/x/JDrop.exe"},
                          {"name": "SHA256SUMS.txt", "browser_download_url": "http://127.0.0.1/x/SHA256SUMS.txt"}],
               "html_url": "https://github.com/JIONGLEO/JDrop/releases/tag/v4.8.4"}
    orig_get = update_checker._get_json
    update_checker._get_json = lambda url: fixture
    checker.check_async(manual=True)
    time.sleep(0.5)
    ev = evq.get_nowait()
    check("U1 检测事件", ev["type"] == "update_available" and ev["version"] == "v4.8.4")
    update_checker._get_json = orig_get

    # ---------- U2 下载 + 校验（本地资产服务器） ----------
    asset_dir = tmp / "assets"
    asset_dir.mkdir()
    fake_exe = os.urandom(2 * 1024 * 1024)
    (asset_dir / "JDrop.exe").write_bytes(fake_exe)
    good_sha = hashlib.sha256(fake_exe).hexdigest()
    (asset_dir / "SHA256SUMS.txt").write_text(f"{good_sha}  JDrop.exe\n", encoding="utf-8")
    from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
    os.chdir(asset_dir)
    asrv = ThreadingHTTPServer(("127.0.0.1", 0), SimpleHTTPRequestHandler)
    aport = asrv.server_address[1]
    threading.Thread(target=asrv.serve_forever, daemon=True).start()
    import urllib.request
    orig_opener = update_checker._opener
    update_checker._opener = lambda: urllib.request.build_opener(urllib.request.ProxyHandler({}))
    checker.latest["assets"] = {
        "JDrop.exe": f"http://127.0.0.1:{aport}/JDrop.exe",
        "SHA256SUMS.txt": f"http://127.0.0.1:{aport}/SHA256SUMS.txt"}
    update_checker.updates_dir = lambda: tmp / "updates"
    (tmp / "updates").mkdir(exist_ok=True)
    checker.state = "available"
    checker.download_async()
    deadline = time.time() + 20
    while checker.state == "downloading" and time.time() < deadline:
        time.sleep(0.1)
    check("U2 下载校验完成", checker.state == "ready"
          and Path(checker.downloaded_path).read_bytes() == fake_exe)
    # 哈希不符
    (asset_dir / "SHA256SUMS.txt").write_text("0" * 64 + "  JDrop.exe\n", encoding="utf-8")
    checker.state = "available"
    checker.download_async()
    deadline = time.time() + 20
    while checker.state == "downloading" and time.time() < deadline:
        time.sleep(0.1)
    check("U2 哈希不符拒绝", checker.state == "available" and "校验不符" in checker.error)
    update_checker._opener = orig_opener
    asrv.shutdown()

    # ---------- L1 启动器覆盖 ----------
    launcher._msg = lambda *a, **k: None   # 测试中不弹系统对话框
    inst = tmp / "install"
    inst.mkdir()
    old = inst / "JDrop.exe"
    old.write_bytes(b"OLD-VERSION")
    staged = tmp / "staged.exe"
    staged.write_bytes(fake_exe)
    ok = launcher.apply_update(staged, old, expect_sha=good_sha, restart=False)
    check("L1 覆盖成功", ok and old.read_bytes() == fake_exe and not staged.exists())
    bad = tmp / "bad.exe"
    bad.write_bytes(b"EVIL")
    ok = launcher.apply_update(bad, old, expect_sha=good_sha, restart=False)
    check("L1 sha 不符拒绝", not ok and old.read_bytes() == fake_exe)
    # 占用等待：打开目标句柄模拟运行中（r+b 独占共享？Windows open 默认共享读写，
    # 用 msvcrt locking 模拟拒绝写）
    import msvcrt
    fh = open(old, "r+b")
    msvcrt.locking(fh.fileno(), msvcrt.LK_NBLCK, 1)
    launcher.WAIT_EXIT_MAX = 1.5
    staged2 = tmp / "staged2.exe"
    staged2.write_bytes(b"NEW2")
    t0 = time.time()
    ok = launcher.apply_update(staged2, old, restart=False)
    elapsed = time.time() - t0
    msvcrt.locking(fh.fileno(), msvcrt.LK_UNLCK, 1)
    fh.close()
    check("L1 运行中等待后放弃", not ok and elapsed >= 1.0 and old.read_bytes() == fake_exe)

    # ---------- 汇总 ----------
    node.server.shutdown()
    node2.server.shutdown()
    node3.server.shutdown()
    print(f"\n==== {CHECKS - len(FAILS)}/{CHECKS} 通过 ====", flush=True)
    if FAILS:
        print("失败项：", FAILS)
        return 1
    print("MOBILE_V483_OK")
    return 0


if __name__ == "__main__":
    sys.exit(main())
