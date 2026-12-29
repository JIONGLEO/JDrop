# -*- coding: utf-8 -*-
"""V4.9 D 阶段验收：双网关实例（独立数据目录）+ 真实 HTTP 网页端模拟。

覆盖规范 §10.5 可在单机验证的部分：
跨网关发现/信任、统一设备列表、六路径互传、多目标、文字路由、
跨 origin 恢复授权、网关退出路由撤销、伪造/重放/越权拒绝。
真机（双物理电脑 + iPhone/Android）项在报告中标记未验证。
"""
import hashlib
import http.client
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

BASE = Path(__file__).resolve().parents[1]
PY = sys.executable
PASS, FAIL = [], []


def check(name, cond, extra=""):
    (PASS if cond else FAIL).append(name)
    print(("PASS " if cond else "FAIL ") + name + (f" | {extra}" if extra and not cond else ""))


def sha(b):
    return hashlib.sha256(b).hexdigest()


class GW:
    def __init__(self, tmp, name, ctl=None):
        self.name = name
        if ctl is None:
            import socket
            with socket.socket() as s:
                s.bind(("127.0.0.1", 0))
                ctl = s.getsockname()[1]
        self.ctl = ctl
        env = dict(os.environ)
        env["LOCALAPPDATA"] = str(tmp / name)
        env["PYTHONIOENCODING"] = "utf-8"
        (tmp / name).mkdir(parents=True, exist_ok=True)
        self.proc = subprocess.Popen(
            [PY, str(BASE / "tests" / "gw_worker49.py"), str(ctl), name],
            env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
            encoding="utf-8", errors="replace")
        line = ""
        deadline = time.time() + 30
        while time.time() < deadline:
            line = self.proc.stdout.readline()
            if not line:
                break
            if line.startswith("READY"):
                break
        assert line.startswith("READY"), line
        info = self.cmd("info")["data"]
        self.port = info["http_port"]
        self.did = info["device_id"]
        self.share = info["share"]

    def cmd(self, cmd, **kw):
        body = json.dumps({"cmd": cmd, **kw}).encode()
        c = http.client.HTTPConnection("127.0.0.1", self.ctl, timeout=40)
        c.request("POST", "/", body, {"Content-Type": "application/json"})
        r = c.getresponse()
        d = json.loads(r.read())
        c.close()
        return d

    def http(self, method, path, body=None, token="", raw=False, timeout=60):
        c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=timeout)
        headers = {}
        if token:
            headers["X-M-Token"] = token
        data = None
        if body is not None:
            data = body if raw else json.dumps(body).encode()
            headers["Content-Type"] = "application/octet-stream" if raw else "application/json"
        c.request(method, path, data, headers)
        r = c.getresponse()
        payload = r.read()
        c.close()
        if raw:
            return r.status, payload
        try:
            return r.status, json.loads(payload)
        except ValueError:
            return r.status, {}

    def dl(self, fid, token, timeout=60):
        """V4.9.7：下载走一次性票据（query token 回落已移除）。"""
        st, tk = self.http("POST", "/api/m/dlticket", {"id": fid}, token=token)
        assert st == 200 and tk.get("ok"), tk
        return self.http("GET", f"/api/m/download?id={fid}&ticket={tk['data']['ticket']}",
                         raw=True, timeout=timeout)

    def pair(self, name):
        code = self.cmd("pair_code")["data"]["code"]
        st, d = self.http("POST", "/api/m/pair", {"code": code, "device_name": name})
        assert st == 200 and d.get("ok"), d
        return d["data"]

    def stop(self):
        try:
            self.cmd("stop")
        except Exception:
            pass
        try:
            self.proc.wait(timeout=5)
        except Exception:
            self.proc.kill()


def upload(gw, token, name, blob, targets=None):
    body = {"name": name, "size": len(blob)}
    if targets:
        body["targets"] = targets
    st, d = gw.http("POST", "/api/m/upload/init", body, token)
    assert st == 200 and d.get("ok"), d
    uid = d["data"]["upload_id"]
    off = 0
    while off < len(blob):
        chunk = blob[off:off + 4 * 1024 * 1024]
        st, raw = gw.http("POST", f"/api/m/upload/chunk?upload_id={uid}&offset={off}",
                        chunk, token, raw=True)
        d = json.loads(raw)
        assert st == 200, d
        off = d["data"]["offset"]
    st, d = gw.http("POST", "/api/m/upload/finish", {"upload_id": uid}, token)
    assert st == 200 and d.get("ok"), d
    return d["data"]


def wait(fn, timeout=25, interval=0.5):
    deadline = time.time() + timeout
    while time.time() < deadline:
        v = fn()
        if v:
            return v
        time.sleep(interval)
    return None


def main():
    tmp = Path(tempfile.mkdtemp(prefix="jdrop49_route_"))
    a = b = None
    try:
        a = GW(tmp, "gwA")
        b = GW(tmp, "gwB")
        check("双网关独立端口", a.port != b.port and a.port and b.port, f"{a.port}/{b.port}")
        a.cmd("add_peer", ip="127.0.0.1", port=b.port)
        b.cmd("add_peer", ip="127.0.0.1", port=a.port)
        da = a.cmd("directory")["data"]
        check("手动直连识别真实身份", any(d["id"] == b.did for d in da))

        # ---- 信任建立（双方各一次确认）----
        ok = wait(lambda: (a.cmd("trust")["data"].get(b.did) and
                           b.cmd("trust")["data"].get(a.did)) or
                  (b.cmd("confirm_trust", gw_id=a.did)["data"]["confirmed"] and
                   a.cmd("confirm_trust", gw_id=b.did)["data"]["confirmed"] and
                   a.cmd("trust")["data"].get(b.did) and b.cmd("trust")["data"].get(a.did)))
        check("网关信任双方确认记忆", bool(ok))

        # ---- 网页接入 ----
        x = a.pair("iPhone-X")
        y = b.pair("Android-Y")
        check("网页配对带长期 device_id", bool(x.get("device_id")) and bool(y.get("device_id")))

        # ---- 统一设备列表：X 应见 A(原生网关) B(原生) Y(跨网关网页) ----
        def x_sees_all():
            st, d = a.http("GET", "/api/m/devices", token=x["token"])
            ids = {v["id"] for v in d.get("data", {}).get("devices", [])}
            return ids >= {a.did, b.did, y["device_id"]}
        ok = wait(x_sees_all)
        check("X 看到另外三台（含跨网关网页）", bool(ok))
        devs = a.http("GET", "/api/m/devices", token=x["token"])[1]["data"]["devices"]
        check("列表排除自己", all(d["id"] != x["device_id"] for d in devs))
        ok = wait(lambda: {d["id"] for d in b.http("GET", "/api/m/devices", token=y["token"])[1]
                           ["data"]["devices"]} >= {a.did, b.did, x["device_id"]})
        check("Y 看到另外三台（对称）", bool(ok))

        # ---- 路径1：网页X → 网页Y（跨网关）----
        blob = os.urandom(int(os.getenv("JDROP_BENCH_MB","6")) * 1024 * 1024 + 777)
        begin = time.perf_counter()
        fin = upload(a, x["token"], "跨网关.bin", blob, targets=[y["device_id"]])
        uploaded = time.perf_counter()
        tid = fin.get("transfer_id", "")
        check("X→Y 上传网关返回 transfer_id", fin.get("routed") and bool(tid))
        ok = wait(lambda: any(f["name"] == "跨网关.bin" for f in
                              b.http("GET", "/api/m/files", token=y["token"])[1]
                              ["data"]["files"]))
        check("Y 待领取列表出现文件", bool(ok))
        if not ok:
            print("DBG trX:", json.dumps(a.cmd("transfer", tid=tid)["data"],
                                         ensure_ascii=False)[:900])
            print("DBG trY:", json.dumps(b.cmd("all_transfers")["data"],
                                         ensure_ascii=False)[:900])
        files = b.http("GET", "/api/m/files", token=y["token"])[1]["data"]["files"]
        fid = next(f["id"] for f in files if f["name"] == "跨网关.bin")
        ready = time.perf_counter()
        st, got = b.dl(fid, y["token"])
        end = time.perf_counter()
        size = len(blob)/2**20
        print(f"MiB={size:.3f} upload={size/(uploaded-begin):.2f} download={size/(end-ready):.2f} total={end-begin:.3f}s effective={size/(end-begin):.2f} MiB/s")
        check("Y 下载 SHA256 一致", st == 200 and sha(got) == sha(blob))
        ok = wait(lambda: (a.cmd("transfer", tid=tid)["data"] or {}).get("state") == "完成")
        check("领取确认回传发起网关=完成", bool(ok))

        # ---- 路径2：网页Y → 网页X（反向跨网关）----
        blob2 = os.urandom(3 * 1024 * 1024 + 13)
        fin2 = upload(b, y["token"], "反向.bin", blob2, targets=[x["device_id"]])
        ok = wait(lambda: any(f["name"] == "反向.bin" for f in
                              a.http("GET", "/api/m/files", token=x["token"])[1]
                              ["data"]["files"]))
        check("Y→X 反向跨网关待领取", bool(ok))
        fid2 = next(f["id"] for f in a.http("GET", "/api/m/files", token=x["token"])[1]
                    ["data"]["files"] if f["name"] == "反向.bin")
        st, got2 = a.dl(fid2, x["token"])
        check("X 下载反向文件 SHA 一致", st == 200 and sha(got2) == sha(blob2))

        # ---- 路径3：网页X → 原生B ----
        blob3 = os.urandom(2 * 1024 * 1024 + 5)
        fin3 = upload(a, x["token"], "到原生B.bin", blob3, targets=[b.did])
        ok = wait(lambda: (Path(b.share) / "到原生B.bin").exists())
        check("X→原生B 落盘", bool(ok))
        if not ok:
            print("DBG tr3:", json.dumps(a.cmd("transfer", tid=fin3["transfer_id"])["data"],
                                        ensure_ascii=False)[:800])
        if ok:
            check("X→原生B SHA 一致", sha((Path(b.share) / "到原生B.bin").read_bytes()) == sha(blob3))

        # ---- 路径4：原生B → 网页X ----
        src = tmp / "native_src.bin"
        src.write_bytes(os.urandom(1024 * 1024 + 3))
        res4 = b.cmd("send_files", paths=[str(src)], targets=[x["device_id"]])
        ok = wait(lambda: any(f["name"] == "native_src.bin" for f in
                              a.http("GET", "/api/m/files", token=x["token"])[1]
                              ["data"]["files"]))
        check("原生B→X 待领取", bool(ok))
        if not ok:
            print("DBG remoteB:", json.dumps(b.cmd("remote")["data"], ensure_ascii=False)[:600])
            print("DBG transfersB:", json.dumps(
                {t: {k: v.get(k) for k in ("state", "targets")}
                 for t, v in (b.cmd("all_transfers")["data"] or {}).items()},
                ensure_ascii=False)[:800])
        fid3 = next(f["id"] for f in a.http("GET", "/api/m/files", token=x["token"])[1]
                    ["data"]["files"] if f["name"] == "native_src.bin")
        st, got3 = a.dl(fid3, x["token"])
        check("原生B→X SHA 一致", st == 200 and sha(got3) == sha(src.read_bytes()))

        # ---- 文字跨网关 ----
        st, d = a.http("POST", "/api/m/message/send",
                       {"targets": [y["device_id"]], "text": "你好 Y https://example.com"},
                       x["token"])
        check("X→Y 文字发送 200", st == 200 and d.get("ok"), str(d))
        ok = wait(lambda: any(m["text"].startswith("你好 Y") for m in
                              b.http("GET", "/api/m/message/inbox", token=y["token"])[1]
                              ["data"]["messages"]))
        check("Y inbox 收到跨网关文字", bool(ok))
        # 网页 → 所属网关本机（native-local 路由，回归 KeyError:'gateway_id'）
        st, d = a.http("POST", "/api/m/message/send",
                       {"targets": [a.did], "text": "给本机电脑的文字"},
                       x["token"])
        check("X→本网关电脑 文字发送 200", st == 200 and d.get("ok"), str(d))

        # ---- 多目标混合 + 单目标失败不影响其他 ----
        blob4 = os.urandom(512 * 1024)
        fin4 = upload(a, x["token"], "群发.bin", blob4,
                      targets=[y["device_id"], b.did, "nonexistent-device"])
        tid4 = fin4["transfer_id"]
        tr = wait(lambda: (a.cmd("transfer", tid=tid4)["data"] or {}).get("targets", {})
                  .get("nonexistent-device", {}).get("state") == "失败" and
                  (a.cmd("transfer", tid=tid4)["data"] or {}).get("targets", {})
                  .get(b.did, {}).get("state") in ("完成", "传输中") and
                  a.cmd("transfer", tid=tid4)["data"] or None)
        check("多目标：坏目标失败不拖累其他", bool(tr))

        # ---- 安全：伪造 / 重放 / 越权 ----
        st, d = b.http("POST", "/api/gw/sync", {})
        check("无签名网关请求拒绝", st == 403)
        # V4.9.7：越权经取票接口验证（票据绑定会话，他人取票直接 403）
        st, tk = a.http("POST", "/api/m/dlticket", {"id": fid}, token=x["token"])
        check("越权下载他人文件拒绝", st == 403)
        st, d = a.http("POST", "/api/m/transfer/cancel", {"transfer_id": tid}, y["token"])
        check("非参与者取消拒绝", st == 403)

        # ---- 跨 origin 恢复授权：X 的恢复码在 B 使用 ----
        st, d = a.http("POST", "/api/m/recovery_code", {}, x["token"])
        rcode = d["data"]["code"]
        st, d = b.http("POST", "/api/m/recover", {"code": rcode, "device_name": "iPhone-X"})
        check("跨网关恢复 device_id 不变", st == 200 and d.get("data", {}).get("device_id") == x["device_id"], str(d))
        newtok = d.get("data", {}).get("token", "")
        st, d = a.http("GET", "/api/m/info", token=x["token"])
        check("恢复后旧凭证立即失效", st == 403)
        st, d = b.http("GET", "/api/m/info", token=newtok)
        check("新凭证在本网关可用", st == 200)
        st, d = b.http("POST", "/api/m/recover", {"code": rcode})
        check("恢复码单次使用", st == 403)

        # ---- 网关退出：路由撤销 ----
        b_did = b.did
        b.stop()
        b = None
        def b_routes_offline():
            r = [d for d in a.cmd("remote")["data"] if d["gateway_id"] == b_did]
            return bool(r) and all(not d["online"] for d in r)
        ok = wait(b_routes_offline, timeout=30)
        check("网关退出后远端路由离线", bool(ok))
    finally:
        for g in (a, b):
            if g:
                g.stop()
        for d in tmp.glob("*/XiaoJiong/LANDrop/crash.log"):
            print("CRASH", d, d.read_text(encoding="utf-8", errors="ignore")[-2000:])
        shutil.rmtree(tmp, ignore_errors=True)
    print(f"\n{len(PASS)} passed, {len(FAIL)} failed")
    if FAIL:
        print("FAILED:", FAIL)
        sys.exit(1)


if __name__ == "__main__":
    main()
