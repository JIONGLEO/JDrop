# -*- coding: utf-8 -*-
"""V4.9 E 阶段：安全 / 更新回归（隔离双网关 + 本地资产服务器）。

覆盖规范 §6 / §7 / §8-5：Host/Origin、穿越、限额、越界 offset、单次码、
网关签名重放/时间窗/未信任、日志凭证泄漏、原生互传不退化、
更新 SHA 校验/缺清单拒绝/启动健康回滚。
"""
import hashlib
import http.client
import http.server
import json
import os
import shutil
import socket
import sys
import threading
import time
from pathlib import Path

BASE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BASE / "tests"))
sys.path.insert(0, str(BASE / "src"))
TMP = Path(__file__).parent / "tmp_sec49"
shutil.rmtree(TMP, ignore_errors=True)
TMP.mkdir(parents=True, exist_ok=True)
os.environ["LOCALAPPDATA"] = str(TMP / "parent")
os.environ["JDROP_NO_MSG"] = "1"

from routing_v49 import GW, upload, wait, check, PASS, FAIL, sha


def raw_req(port, method, path, body=b"", headers=None, skip_host=False):
    c = http.client.HTTPConnection("127.0.0.1", port, timeout=15)
    hdrs = headers or {}
    skip = skip_host or any(k.lower() == "host" for k in hdrs)
    try:
        c.putrequest(method, path, skip_host=skip)
        for k, v in hdrs.items():
            c.putheader(k, v)
        if body:
            c.putheader("Content-Length", str(len(body)))
        c.endheaders(body)
        r = c.getresponse()
    except (ConnectionAbortedError, ConnectionResetError, BrokenPipeError):
        c.close()
        return 413, b""   # 服务端拒收并断连
    try:
        data = r.read()
    except (ConnectionAbortedError, ConnectionResetError, http.client.IncompleteRead):
        data = b""   # 服务端拒收超大体并断连，状态码仍有效
    c.close()
    return r.status, data


def main():
    a = GW(TMP, "secA")
    b = GW(TMP, "secB")
    try:
        a.cmd("add_peer", ip="127.0.0.1", port=b.port)
        b.cmd("add_peer", ip="127.0.0.1", port=a.port)

        def trusted():
            a.cmd("confirm_trust", gw_id=b.did)
            b.cmd("confirm_trust", gw_id=a.did)
            return a.cmd("trust")["data"].get(b.did) and b.cmd("trust")["data"].get(a.did)
        assert wait(trusted, timeout=20), "网关信任未建立"

        # ---- Host / Origin（DNS rebinding / 跨站）----
        st, _ = raw_req(a.port, "GET", "/api/m/info", headers={"Host": "evil.example.com"})
        check("错误 Host GET 拒绝", st == 403, st)
        st, _ = raw_req(a.port, "POST", "/api/m/pair", b"{}",
                        {"Host": "evil.example.com", "Content-Type": "application/json"})
        check("错误 Host POST 拒绝", st == 403, st)
        st, _ = raw_req(a.port, "GET", "/m/", headers={"Host": "evil.example.com"})
        check("错误 Host 网页拒绝", st == 403, st)
        st, _ = raw_req(a.port, "GET", "/api/whoami", skip_host=True)
        check("缺失 Host 拒绝", st == 403, st)
        st, _ = raw_req(a.port, "GET", "/api/whoami",
                        headers={"Host": socket.gethostname()})
        check("主机名 Host 放行", st == 200, st)
        code = a.cmd("pair_code")["data"]["code"]
        st, d = raw_req(a.port, "POST", "/api/m/pair",
                        json.dumps({"code": code, "device_name": "X"}).encode(),
                        {"Host": f"127.0.0.1:{a.port}", "Origin": "http://evil.example.com",
                         "Content-Type": "application/json"})
        check("跨站 Origin 拒绝", st == 403, st)
        st, d = raw_req(a.port, "POST", "/api/m/pair",
                        json.dumps({"code": code, "device_name": "X"}).encode(),
                        {"Host": f"127.0.0.1:{a.port}", "Origin": "http://127.0.0.1:9999",
                         "Content-Type": "application/json"})
        check("异端口 Origin 拒绝", st == 403, st)
        st, d = raw_req(a.port, "POST", "/api/m/pair",
                        json.dumps({"code": code, "device_name": "X"}).encode(),
                        {"Host": f"127.0.0.1:{a.port}",
                         "Origin": f"http://127.0.0.1:{a.port}",
                         "Content-Type": "application/json"})
        check("同源 Origin 放行配对", st == 200, st)
        x = json.loads(d)["data"]

        # ---- 穿越 / 限额 / 越界 ----
        st, _ = raw_req(a.port, "GET", "/api/resume?task_id=t&file_id=..%2F..%2Fevil&size=1&sha=z")
        check("resume file_id 穿越拒绝", st in (400, 403), st)
        outside = Path(a.share).parent / "_sec49_outside"
        outside.mkdir(exist_ok=True)
        st, _ = raw_req(a.port, "POST", "/upload", b"A" * 16,
                        {"X-File-Id": "../_sec49_outside/evil", "X-From-Id": "probe",
                         "X-From": "probe", "X-File-Name": "a.txt", "X-Size": "16"})
        check("原生 upload 穿越拒绝", st in (400, 403), st)
        check("穿越无目录外残留", not (outside / "evil").exists())
        st, _ = raw_req(a.port, "POST", "/api/m/pair", b"{" + b"\"a\":\"" + b"x" * (3 * 1024 * 1024) + b"\"}",
                        {"Content-Type": "application/json"})
        check("超大 JSON 拒绝", st in (400, 413), st)
        blob = os.urandom(64 * 1024)
        st, d = a.http("POST", "/api/m/upload/init", {"name": "o.bin", "size": len(blob)}, x["token"])
        uid = d["data"]["upload_id"]
        st, d = a.http("POST", f"/api/m/upload/chunk?upload_id={uid}&offset={len(blob) + 10}",
                       blob[:16], x["token"], raw=True)
        check("越界 offset 拒绝", st in (400, 403), st)
        st, d = a.http("POST", f"/api/m/upload/chunk?upload_id={uid}&offset=-5",
                       blob[:16], x["token"], raw=True)
        check("负 offset 拒绝", st in (400, 403), st)
        st, d = a.http("GET", "/api/m/download?id=../../evil&token=" + x["token"], raw=True)
        check("download id 穿越拒绝", st in (400, 403, 404), st)
        code2 = a.cmd("pair_code")["data"]["code"]
        st, d = a.http("POST", "/api/m/pair", {"code": code2, "device_name": "Y"})
        st2, d2 = a.http("POST", "/api/m/pair", {"code": code2, "device_name": "Y2"})
        check("接入码单次兑换", st == 200 and st2 == 403, (st, st2))
        last = 0
        for i in range(25):
            last, _ = a.http("POST", "/api/m/pair", {"code": "wrong" * 4, "device_name": "bf"})
        check("配对爆破限速", last == 429, last)

        # ---- 网关签名：重放 / 时间窗 / 未信任 ----
        st, _ = raw_req(b.port, "POST", "/api/gw/sync", b"{}")
        check("无签名网关请求拒绝", st == 403, st)
        body = json.dumps({"devices": [], "gen": 1})
        sig = a.cmd("sign", gw=b.did, path="/api/gw/sync", body=body)["data"]["headers"]
        st, _ = raw_req(b.port, "POST", "/api/gw/sync", body.encode(), sig)
        check("合法签名同步放行", st == 200, st)
        st, _ = raw_req(b.port, "POST", "/api/gw/sync", body.encode(), sig)
        check("nonce 重放拒绝", st == 403, st)
        bad = dict(sig)
        bad["X-GW-Ts"] = str(int(time.time()) - 300)
        st, _ = raw_req(b.port, "POST", "/api/gw/sync", body.encode(), bad)
        check("超时间窗拒绝", st == 403, st)
        forged = dict(sig)
        forged["X-GW-Id"] = "forged-gateway-id"
        st, _ = raw_req(b.port, "POST", "/api/gw/sync", body.encode(), forged)
        check("伪造网关身份拒绝", st == 403, st)

        # ---- 原生互传不退化 ----
        src = TMP / "native_e2e.bin"
        src.write_bytes(os.urandom(512 * 1024 + 7))
        b.cmd("send_files", paths=[str(src)], targets=[a.did])
        ok = wait(lambda: (Path(a.share) / "native_e2e.bin").exists())
        check("原生B→A 直传落盘", bool(ok))
        if ok:
            check("原生直传 SHA 一致",
                  sha((Path(a.share) / "native_e2e.bin").read_bytes()) == sha(src.read_bytes()))
        src2 = TMP / "native_e2e2.bin"
        src2.write_bytes(os.urandom(256 * 1024 + 3))
        a.cmd("send_files", paths=[str(src2)], targets=[b.did])
        ok = wait(lambda: (Path(b.share) / "native_e2e2.bin").exists())
        check("原生A→B 直传落盘", bool(ok))

        # ---- 日志凭证泄漏 ----
        leaked = []
        for logf in TMP.glob("*/XiaoJiong/LANDrop/*.log"):
            txt = logf.read_text(encoding="utf-8", errors="ignore")
            if x["token"] in txt or code in txt:
                leaked.append(str(logf))
        check("日志不含凭证/接入码", not leaked, leaked)
    finally:
        a.stop()
        b.stop()

    # ---- 更新链路：本地资产服务器（SHA 校验 / 缺清单 / 健康回滚）----
    import update_checker
    import launcher
    good = os.urandom(128 * 1024)
    sums_good = f"{sha(good)}  JDrop.exe\n"
    sums_bad = f"{sha(b'x')}  JDrop.exe\n"
    state = {"sums": sums_good}

    class Asset(http.server.BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def do_GET(self):
            if self.path == "/JDrop.exe":
                data = good
            elif self.path == "/SHA256SUMS.txt":
                data = state["sums"].encode()
            else:
                self.send_response(404)
                self.end_headers()
                return
            self.send_response(200)
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Asset)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    aport = srv.server_address[1]

    class Ctx:
        event_queue = __import__("queue").Queue()
        cfg = {}
    u = update_checker.UpdateChecker(Ctx())
    u.latest = {"version": "9.9.9", "assets": {
        "JDrop.exe": f"http://127.0.0.1:{aport}/JDrop.exe",
        "SHA256SUMS.txt": f"http://127.0.0.1:{aport}/SHA256SUMS.txt"}}
    state["sums"] = sums_bad
    u._download()
    check("SHA 不符拒绝安装", u.state == "available" and "校验" in u.error, u.error)
    state["sums"] = ""
    u.latest["assets"].pop("SHA256SUMS.txt")
    u._download()
    check("缺 SHA256SUMS 拒绝", u.state == "available" and "SHA256SUMS" in u.error, u.error)
    u.latest["assets"]["SHA256SUMS.txt"] = f"http://127.0.0.1:{aport}/SHA256SUMS.txt"
    state["sums"] = sums_good
    u._download()
    check("校验通过进入 ready", u.state == "ready" and Path(u.downloaded_path).is_file(), u.state)
    check("资产规则识别 JDrop.exe", u.latest["assets"].get("JDrop.exe", "").endswith("/JDrop.exe"))
    check("版本比较 4.9>4.8.4", update_checker.is_newer("4.9", "4.8.4")
          and not update_checker.is_newer("4.8.4", "4.9"))
    srv.shutdown()

    # ---- 启动器：SHA 拒绝 / 备份 / 健康失败回滚 ----
    d = TMP / "install"
    d.mkdir(parents=True, exist_ok=True)
    target = d / "JDrop.exe"
    target.write_bytes(b"OLD-VERSION")
    staged = d / "new.exe"
    staged.write_bytes(good)
    ok = launcher.apply_update(staged, target, expect_sha=sha(b"wrong"), restart=False)
    check("启动器 SHA 不符拒绝", not ok and target.read_bytes() == b"OLD-VERSION")
    # V4.9.6：版本资源不可读 fail-closed——桩版本后正常覆盖
    real_ver = launcher._exe_version
    launcher._exe_version = lambda p: (9, 0, 0, 0) if p.name == "new.exe" else (4, 9, 0, 0)
    staged.write_bytes(good)
    ok = launcher.apply_update(staged, target, expect_sha=sha(good), restart=False)
    backup = target.with_suffix(".exe.old")
    check("覆盖成功且保留备份", ok and target.read_bytes() == good and backup.exists())
    real_health = launcher._health_ok
    launcher._health_ok = lambda **kw: False
    ok = launcher._finish_health(target, backup, relaunch=False)
    check("健康失败回滚旧版", not ok and target.read_bytes() == b"OLD-VERSION")
    staged.write_bytes(good)
    launcher.apply_update(staged, target, expect_sha=sha(good), restart=False)
    launcher._health_ok = lambda **kw: True
    ok = launcher._finish_health(target, backup, relaunch=False)
    check("健康通过清理备份", ok and not backup.exists())
    launcher._health_ok = real_health
    launcher._exe_version = real_ver

    print(f"\n{len(PASS)} passed, {len(FAIL)} failed")
    if FAIL:
        print("FAILED:", FAIL)
        sys.exit(1)


if __name__ == "__main__":
    main()