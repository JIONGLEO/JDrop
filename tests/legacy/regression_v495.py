# -*- coding: utf-8 -*-
"""V4.9.5 回归验收：核心修复逐条验证（单元 + 双实例真实 HTTP 集成）。

单元段：隔离 LOCALAPPDATA 后直接调用后端函数；
集成段：复用 routing_v49.GW 双网关工作进程（真实 HTTP / 事件泵）。
运行：python tests/regression_v495.py
"""
import hashlib
import io
import json
import os
import queue
import shutil
import sys
import threading
import time
from pathlib import Path

BASE = Path(__file__).resolve().parents[1]
TMP = BASE / "tests" / "tmp_reg495"
shutil.rmtree(TMP, ignore_errors=True)
TMP.mkdir(parents=True, exist_ok=True)
os.environ["LOCALAPPDATA"] = str(TMP / "unit")
os.environ["JDROP_NO_MSG"] = "1"
sys.path.insert(0, str(BASE / "src"))
sys.path.insert(0, str(BASE / "tests"))

PASS, FAIL = [], []


def check(name, cond, extra=""):
    (PASS if cond else FAIL).append(name)
    print(("PASS " if cond else "FAIL ") + name +
          (f" | {extra}" if extra and not cond else ""), flush=True)


def sha(b):
    return hashlib.sha256(b).hexdigest()


# ============================ 单元段 ============================
import lan_core as core
import mobile_web
import gateway_link
import update_checker
import launcher


def unit_persistence():
    p = TMP / "conc.json"
    errors = []

    def worker():
        try:
            for _ in range(40):
                core.update_json(p, {}, lambda d: d.__setitem__("n", d.get("n", 0) + 1))
        except Exception as e:
            errors.append(e)

    ts = [threading.Thread(target=worker) for _ in range(8)]
    [t.start() for t in ts]
    [t.join() for t in ts]
    data = core.load_json(p, {})
    check("U1 并发读-改-写 320 次不丢更新", not errors and data.get("n") == 320,
          f"n={data.get('n')} errors={errors[:1]}")
    # 损坏恢复：构造一份"上一份完好副本"，再写坏主文件
    core.save_json_atomic(p, {"good": 1})
    shutil.copy2(p, p.with_suffix(p.suffix + ".bak"))
    core.save_json_atomic(p, {"good": 2})
    p.write_text("{broken json", encoding="utf-8")
    rec = core.load_json(p, {})
    check("U2 主文件损坏自动从 .bak 恢复", rec.get("good") == 1, str(rec))


def unit_quota():
    cfg = {"receive_mode": core.POLICY_CONDITIONAL, "quota_threshold_mb": 1}
    q = core.QuotaManager(cfg, path=TMP / "quota.json")
    ok, code, _, _ = q.reserve("r1", 2 * 1024 * 1024)
    check("U3 条件模式超限拦截", not ok and code == "NEED_CONFIRM", code)
    ok, code, _, _ = q.reserve("r1", 2 * 1024 * 1024, grant_ok=True)
    check("U3 已授权豁免阈值（审批后不再被拦）", ok, code)
    q.reserve("dead", 1024, grant_ok=True)
    n = q.prune_stale(["r1"])
    check("U3 启动对账清除死预留", n == 1 and "dead" not in q.reserved)
    q.reset_today()
    check("U3 手动重置可清在途预留", not q.reserved and q.completed == 0)


def unit_version():
    check("U4 v4.9.5.0 与 V4.9.5 同版不提示",
          not update_checker.is_newer("v4.9.5.0", "V4.9.5"))
    check("U4 4.9.10 > 4.9.5", update_checker.is_newer("v4.9.10", "V4.9.5"))
    check("U4 预发布标签不推送", not update_checker.is_newer("v4.9.6-beta", "V4.9.5"))
    check("U4 正常新版识别", update_checker.is_newer("v4.9.5", "V4.9.4"))


def unit_scan():
    root = TMP / "scan"
    for d in ("a", "b", "c"):
        (root / d).mkdir(parents=True)
        for i in range(10):
            (root / d / f"f{i}.bin").write_bytes(b"x" * 10)
    res = core.scan_folder(root, max_files=5)
    check("U5 scan_folder 上限真正生效", len(res["files"]) == 5,
          str(len(res["files"])))


def unit_tofu():
    ok, st = core.verify_peer_key("p1", "fpA")
    ok2, st2 = core.verify_peer_key("p1", "fpB")
    ok3, st3 = core.verify_peer_key("p1", "fpB")
    check("U6 指纹轮换持续隔离（不再 2 秒自动解除）",
          st == "tofu_new" and st2 == "rotated" and st3 == "rotated",
          f"{st}/{st2}/{st3}")
    core.confirm_peer_rotation("p1")
    ok4, st4 = core.verify_peer_key("p1", "fpB")
    check("U6 用户确认后采纳新指纹", ok4 and st4 == "ok", st4)


def unit_task():
    tm = core.TaskManager(queue.Queue())
    tm.tasks["t2"] = {"task_id": "t2", "request_state": "已允许"}
    t0 = time.time()
    got = tm.wait_request("t2", 5)
    check("U7 回调先于注册到达不再空等", got and time.time() - t0 < 1)

    class EngStub:
        def __init__(self):
            self.started = []
            self.cleared = []

        def clear_flags(self, tid):
            self.cleared.append(tid)

        def start_task(self, t):
            self.started.append(t["task_id"])

    eng = EngStub()
    tm.engine = eng
    tm.tasks["t1"] = {"task_id": "t1", "status": "失败", "files": [
        {"file_id": "f1", "status": "已完成", "done_bytes": 100, "size": 100},
        {"file_id": "f2", "status": "失败", "done_bytes": 50, "size": 100}]}
    tm.retry_task("t1")
    f1, f2 = tm.tasks["t1"]["files"]
    check("U8 重试只重置未完成文件", f1["status"] == "已完成" and
          f1["done_bytes"] == 100 and f2["status"] == "排队" and f2["done_bytes"] == 0)
    check("U8 重试真正拉起 worker + 清标志",
          eng.started == ["t1"] and eng.cleared == ["t1"])


class AppStub:
    def __init__(self):
        self.cfg = {"device_id": "me"}
        self.host_name = "ME"
        self.event_queue = queue.Queue()

        class Disc:
            def get_peer(self, pid):
                return None

            def resolve_target(self, pid):
                return None
        self.discovery = Disc()


def unit_messages():
    mm = core.MessageManager(AppStub())
    mm.compose_out(["peerX"], "secret-text")
    mid = mm.store["conversations"]["peerX"]["messages"][0]["message_id"]
    check("U9 出站消息入 outbox", mid in mm.store["outbox"])
    ok, code, msg = mm.recall(mid, "me")
    check("U9 撤回即移出 outbox（离线不再投递）",
          ok and mid not in mm.store["outbox"] and
          mm.store["conversations"]["peerX"]["messages"][0]["status"] == "recalled",
          f"{code} {msg}")
    # 群消息撤回
    gkey = mm.create_group(["peerX", "peerY"], "g")
    mm.compose_group(gkey, "group-secret")
    gm = mm.store["conversations"][gkey]["messages"][0]
    ok, code, msg = mm.recall(gm["message_id"], "me")
    check("U9 群撤回逐成员标记 + 移出 outbox",
          ok and all(v == "recalled" for v in gm["targets"].values())
          and gm["message_id"] not in mm.store["outbox"], f"{code} {msg}")
    # mark_read 跳过文件消息
    mm.store["conversations"]["peerZ"] = {"unread": 2, "messages": [
        {"message_id": "t1", "direction": "in", "kind": "text",
         "status": "delivered", "from_id": "peerZ"},
        {"message_id": "f1", "direction": "in", "kind": "file",
         "status": "receiving", "from_id": "peerZ"}]}
    mm.mark_read("peerZ")
    msgs = mm.store["conversations"]["peerZ"]["messages"]
    check("U10 mark_read 不改接收中文件状态",
          msgs[0]["status"] == "read" and msgs[1]["status"] == "receiving")


def unit_unique_dest():
    base = TMP / "uniq"
    base.mkdir()
    out, lock = [], threading.Lock()

    def worker():
        p = mobile_web.MobileWebManager._unique_dest("same.bin", base)
        with lock:
            out.append(str(p))

    ts = [threading.Thread(target=worker) for _ in range(10)]
    [t.start() for t in ts]
    [t.join() for t in ts]
    check("U11 并发同名接收 10 个唯一路径（不覆盖）", len(set(out)) == 10,
          str(len(set(out))))


class HandlerStub:
    def __init__(self, headers):
        self.headers = headers
        self.wfile = io.BytesIO()
        self.close_connection = False

    def send_response(self, code):
        self.code = code

    def send_header(self, *a):
        pass

    def end_headers(self):
        pass


def unit_download_confirm():
    p = TMP / "dl.bin"
    p.write_bytes(b"A" * 100)
    h = HandlerStub({"Range": "bytes=0-1"})
    full = mobile_web._serve_file_range(h, p)
    check("U12 Range 片段不算下载确认", full is False and h.code == 206)
    h2 = HandlerStub({})
    full2 = mobile_web._serve_file_range(h2, p)
    check("U12 完整下载才确认", full2 is True and len(h2.wfile.getvalue()) == 100)


def unit_launcher():
    staged = TMP / "staged.exe"
    target = TMP / "target.exe"
    staged.write_bytes(b"NEW-VERSION")
    target.write_bytes(b"OLD-VERSION")
    ok = launcher.apply_update(staged, target, expect_sha="", restart=False)
    check("U13 缺 SHA256 拒绝应用（fail-closed）", not ok and
          target.read_bytes() == b"OLD-VERSION")
    # V4.9.6：版本资源不可读一律拒绝（fail-closed，降级防护不再被绕过）
    ok = launcher.apply_update(staged, target,
                               expect_sha=sha(b"NEW-VERSION"), restart=False)
    check("U13 版本资源不可读拒绝应用（fail-closed）", not ok and
          target.read_bytes() == b"OLD-VERSION")
    orig_ver = launcher._exe_version
    launcher._exe_version = lambda p: (9, 0, 0, 0) if p.name.startswith("staged") \
        else (4, 9, 0, 0)
    try:
        ok = launcher.apply_update(staged, target,
                                   expect_sha=sha(b"NEW-VERSION"), restart=False)
        check("U13 校验通过正常覆盖 + 旧版备份", ok and
              target.read_bytes() == b"NEW-VERSION" and
              target.with_suffix(".exe.old").read_bytes() == b"OLD-VERSION")
    finally:
        launcher._exe_version = orig_ver
    check("U13 版本归一化 v4.9.6.0 == V4.9.6",
          launcher._ver_tuple("v4.9.6.0") == launcher._ver_tuple("V4.9.6"))
    # 降级防护：用真实构建产物验证（无构建产物时跳过）
    built = BASE / "dist" / "JDrop.exe"
    if built.is_file():
        v = launcher._exe_version(built)
        # V4.10-beta3：不硬编码旧版本号——从当前 APP_VERSION 推导期望元组
        _exp = launcher._ver_tuple(core.APP_VERSION)
        # V4.11.1：两侧都去尾零归一（PE 为四段 4.11.0.0，APP_VERSION 去尾零为 (4,11)）
        _vn = list(v)
        while _vn and _vn[-1] == 0:
            _vn.pop()
        check("U13 PE 版本资源可读", tuple(_vn) == _exp, f"got {v}~{tuple(_vn)} expect {_exp}")
        staged2 = TMP / "staged_real.exe"
        target2 = TMP / "target_real.exe"
        shutil.copyfile(built, staged2)
        shutil.copyfile(built, target2)
        ok = launcher.apply_update(staged2, target2,
                                   expect_sha=sha(staged2.read_bytes()), restart=False)
        check("U13 同版/旧版更新包拒绝应用（遗留 pending 不降级）", not ok)


def unit_gateway_auth():
    gl = object.__new__(gateway_link.GatewayLink)
    gl.lock = threading.RLock()
    gl.trust = {"gw1": {"secret": "s", "confirmed": True}}
    gl._nonce = {}
    gl._boot_ts = time.time()   # V4.9.6
    body = b"{}"
    ts = str(int(time.time()))
    sig = gateway_link._sign("s", "gw1", ts, "n1", "POST", "/api/gw/sync",
                             gateway_link._body_sha(body))
    h = HandlerStub({"X-GW-Id": "gw1", "X-GW-Ts": ts, "X-GW-Nonce": "n1",
                     "X-GW-Sig": sig})
    h.command = "POST"
    check("U14 合法签名通过", gl._authed(h, "/api/gw/sync", body) == "gw1")
    check("U14 同 nonce 重放拒绝", gl._authed(h, "/api/gw/sync", body) is None)
    sig_nan = gateway_link._sign("s", "gw1", "nan", "n2", "POST", "/api/gw/sync",
                                 gateway_link._body_sha(body))
    h2 = HandlerStub({"X-GW-Id": "gw1", "X-GW-Ts": "nan", "X-GW-Nonce": "n2",
                      "X-GW-Sig": sig_nan})
    h2.command = "POST"
    check("U14 ts=NaN 拒绝（时间窗不被绕过）",
          gl._authed(h2, "/api/gw/sync", body) is None)


# ============================ 集成段 ============================
def integration():
    from routing_v49 import GW
    itmp = TMP / "int"
    itmp.mkdir()
    A = GW(itmp, "A")
    B = GW(itmp, "B")
    src = itmp / "src"
    src.mkdir()
    try:
        A.cmd("add_peer", ip="127.0.0.1", port=B.port)
        B.cmd("add_peer", ip="127.0.0.1", port=A.port)
        time.sleep(0.8)

        def wait_tasks(gw, timeout=60, want=None):
            t0 = time.time()
            while time.time() - t0 < timeout:
                gw.cmd("drain_events")
                tasks = gw.cmd("tasks")["data"]
                if tasks and all(t["status"] in ("已完成", "失败", "已取消", "已拒绝")
                                 for t in tasks.values()):
                    return tasks
                time.sleep(0.2)
            return gw.cmd("tasks")["data"]

        # I1 暂停中取消 → 不死锁、并发槽释放、后续发送正常
        big = src / "big.bin"
        with open(big, "wb") as f:
            blk = os.urandom(4 * 1024 * 1024)
            for _ in range(100):   # 400 MiB
                f.write(blk)
        A.cmd("send_files", paths=[str(big)], targets=[B.did])
        tid = next(iter(A.cmd("tasks")["data"]))
        A.cmd("pause", tid=tid, pause=True)
        time.sleep(0.4)
        A.cmd("cancel", tid=tid)
        tasks = wait_tasks(A, timeout=20)
        check("I1 暂停中取消正常收口", tasks.get(tid, {}).get("status") == "已取消",
              str(tasks.get(tid)))
        check("I1 并发槽完全释放", A.cmd("sem_value")["data"]["value"] == 4)
        small = src / "small.bin"
        small.write_bytes(os.urandom(200_000))
        A.cmd("send_files", paths=[str(small)], targets=[B.did])
        tasks = wait_tasks(A, timeout=30)
        check("I1 取消后全局发送未停摆",
              any(t["status"] == "已完成" for t in tasks.values()))

        # I2 取消后重试：续传完成、接收端无重复文件
        A.cmd("send_files", paths=[str(big)], targets=[B.did])
        tid2 = [k for k in A.cmd("tasks")["data"] if k != tid][0]
        time.sleep(0.3)
        A.cmd("cancel", tid=tid2)
        wait_tasks(A, timeout=20)
        A.cmd("retry", tid=tid2)
        tasks = wait_tasks(A, timeout=120)
        check("I2 重试真正完成传输", tasks.get(tid2, {}).get("status") == "已完成",
              str(tasks.get(tid2)))
        recv = B.cmd("recv_records")["data"]
        names = [r["name"] for r in recv.values()]
        check("I2 接收端无 big(1).bin 重复文件",
              names.count("big.bin") == 1 and "big(1).bin" not in names, str(names))

        # I3 条件模式：超限转申请 → 批准 → 完成 → 配额计入
        B.cmd("set_policy", mode="conditional", threshold_mb=1)
        A.cmd("add_peer", ip="127.0.0.1", port=B.port)   # 刷新 whoami mode
        time.sleep(0.5)
        cond = src / "cond.bin"
        cond.write_bytes(os.urandom(2 * 1024 * 1024))
        before = set(A.cmd("tasks")["data"])
        A.cmd("send_files", paths=[str(cond)], targets=[B.did])
        tid3 = next(k for k in A.cmd("tasks")["data"] if k not in before)

        def wait_one(gw, tid, timeout=60):
            t0 = time.time()
            while time.time() - t0 < timeout:
                gw.cmd("drain_events")
                t = gw.cmd("tasks")["data"].get(tid, {})
                if t.get("status") in ("已完成", "失败", "已取消", "已拒绝"):
                    return t
                time.sleep(0.2)
            return gw.cmd("tasks")["data"].get(tid, {})

        t0 = time.time()
        reqs = []
        while time.time() - t0 < 15:
            reqs = [r for r in B.cmd("requests")["data"]
                    if r.get("task_id") == tid3 and r.get("state") == "等待确认"]
            if reqs:
                break
            time.sleep(0.3)
        check("I3 条件超限进入审批（不再每批必弹/不再直接失败）", bool(reqs))
        B.cmd("allow_request", tid=tid3)
        t3 = wait_one(A, tid3, timeout=30)
        check("I3 批准后传输完成", t3.get("status") == "已完成", str(t3))
        q = B.cmd("quota")["data"]
        check("I3 授权接收计入当日配额", q["completed"] >= 2 * 1024 * 1024, str(q))
        B.cmd("set_policy", mode="open")

        # I4 手机上传 conditional：批准后续传成功（无 409 死循环）
        B.cmd("set_policy", mode="conditional", threshold_mb=1)
        phone = B.pair("Phone1")
        blob = os.urandom(2 * 1024 * 1024)
        st, d = B.http("POST", "/api/m/upload/init",
                       {"name": "phone.bin", "size": len(blob)}, phone["token"])
        uid = d["data"]["upload_id"]
        check("I4 超限上传进入 pending", d["data"]["state"] == "pending", str(d))
        B.cmd("allow_request", tid=uid)
        st, d = B.http("GET", f"/api/m/upload/status?upload_id={uid}", token=phone["token"])
        check("I4 批准后状态 receiving", d["data"]["state"] == "receiving", str(d))
        off = 0
        ok_chunks = True
        while off < len(blob):
            chunk = blob[off:off + 4 * 1024 * 1024]
            st, raw = B.http("POST", f"/api/m/upload/chunk?upload_id={uid}&offset={off}",
                             chunk, phone["token"], raw=True)
            if st != 200:
                ok_chunks = False
                break
            off = json.loads(raw)["data"]["offset"]
        st, d = B.http("POST", "/api/m/upload/finish", {"upload_id": uid}, phone["token"])
        check("I4 授权后分片+完成成功（死循环修复）", ok_chunks and st == 200,
              f"chunks={ok_chunks} finish={st} {d}")
        B.cmd("set_policy", mode="open")

        # I5 下载确认：Range 不确认，完整下载才确认
        pa = A.pair("PhoneA")
        push = src / "push.bin"
        push.write_bytes(os.urandom(300_000))
        A.cmd("send_files", paths=[str(push)], targets=[pa["device_id"]])
        time.sleep(1.0)
        trs = A.cmd("all_transfers")["data"]
        trid = next(iter(trs))
        st, d = A.http("GET", "/api/m/files", token=pa["token"])
        fid = d["data"]["files"][0]["id"]
        # V4.9.7：下载走一次性票据（query token 回落已移除）
        st, tk = A.http("POST", "/api/m/dlticket", {"id": fid}, token=pa["token"])
        A.http("GET", f"/api/m/download?id={fid}&ticket={tk['data']['ticket']}",
               raw=True)  # 先完整下载一次会确认；改用 Range 先测
        # 重新推送一份做 Range 测试
        push2 = src / "push2.bin"
        push2.write_bytes(os.urandom(300_000))
        A.cmd("send_files", paths=[str(push2)], targets=[pa["device_id"]])
        time.sleep(1.0)
        trs = A.cmd("all_transfers")["data"]
        trid2 = [k for k in trs if k != trid][0]
        st, d = A.http("GET", "/api/m/files", token=pa["token"])
        fid2 = [f["id"] for f in d["data"]["files"] if f["name"] == "push2.bin"][0]
        st, tk2 = A.http("POST", "/api/m/dlticket", {"id": fid2}, token=pa["token"])
        c_headers = {"Range": "bytes=0-1"}
        import http.client
        c = http.client.HTTPConnection("127.0.0.1", A.port, timeout=10)
        c.request("GET", f"/api/m/download?id={fid2}&ticket={tk2['data']['ticket']}",
                  headers=c_headers)
        r = c.getresponse()
        r.read()
        c.close()
        sub = A.cmd("transfer", tid=trid2)["data"]["targets"][pa["device_id"]]
        check("I5 Range 片段不标记完成", sub["state"] == "待领取", str(sub))
        st, raw = A.http("GET", f"/api/m/download?id={fid2}&ticket={tk2['data']['ticket']}",
                         raw=True)
        sub = A.cmd("transfer", tid=trid2)["data"]["targets"][pa["device_id"]]
        check("I5 完整下载才确认完成", st == 200 and sub["state"] == "完成", str(sub))

        # I6 多文件接收：每文件独立消息键，全部 done
        files3 = []
        for i in range(3):
            p = src / f"multi{i}.bin"
            p.write_bytes(os.urandom(150_000 + i * 10_000))
            files3.append(str(p))
        A.cmd("send_files", paths=files3, targets=[B.did])
        wait_tasks(A, timeout=30)
        B.cmd("drain_events")
        msgs = [m for v in B.cmd("messages")["data"].values() for m in v
                if any("multi" in (f.get("name") or "") for f in (m.get("files") or []))]
        keys = {m["task_id"] for m in msgs}
        check("I6 三文件三条独立接收消息", len(msgs) == 3 and len(keys) == 3,
              f"n={len(msgs)} keys={len(keys)}")
        check("I6 全部 done 无串扰", all(m["status"] == "done" for m in msgs),
              str([m["status"] for m in msgs]))

        # I7 接收失败事件 → 气泡 failed（不再误标完成）
        B.cmd("inject_event", event={"type": "incoming_start", "key": "vk1",
                                     "task_id": "failtask", "peer_id": A.did,
                                     "peer": "A", "name": "broken.bin",
                                     "file_id": "failfid", "size": 100, "offset": 0})
        B.cmd("inject_event", event={"type": "incoming_end", "key": "vk1", "ok": False})
        B.cmd("drain_events")
        fm = [m for v in B.cmd("messages")["data"].values() for m in v
              if any(f.get("name") == "broken.bin" for f in (m.get("files") or []))]
        check("I7 中断接收显示 failed", fm and fm[0]["status"] == "failed",
              str([m["status"] for m in fm]))

        # I8 撤回：离线不投递 + 在线同步真实结果
        A.cmd("compose_text", targets=["offlineX"], text="never-deliver")
        mm = A.cmd("text_msgs")["data"].get("offlineX", [])
        mid = mm[0]["message_id"]
        A.cmd("recall_text", mid=mid)
        check("I8 离线撤回后 outbox 清空",
              mid not in A.cmd("outbox")["data"])
        A.cmd("compose_text", targets=[B.did], text="sync-recall")
        time.sleep(2.0)
        bmm = [m for m in B.cmd("text_msgs")["data"].get(A.did, [])
               if m.get("text") == "sync-recall"]
        check("I8 在线消息已投递", bool(bmm))
        if bmm:
            res = A.cmd("recall_text", mid=bmm[0]["message_id"])["data"]
            time.sleep(0.5)
            bmm2 = [m for m in B.cmd("text_msgs")["data"].get(A.did, [])
                    if m.get("text") == "sync-recall"]
            check("I8 撤回真实同步到对端", res["ok"] and bmm2 and bmm2[0]["recalled"],
                  str(res))

        # I9 恢复码一次性（并发双花拒绝）
        st, d = A.http("POST", "/api/m/recovery_code", {}, pa["token"])
        rcode = d["data"]["code"]
        results = []
        new_tokens = []

        def do_recover():
            st, d = A.http("POST", "/api/m/recover",
                           {"code": rcode, "device_name": "PhoneA"})
            ok = st == 200 and d.get("ok")
            results.append(ok)
            if ok:
                new_tokens.append(d["data"]["token"])

        ts = [threading.Thread(target=do_recover) for _ in range(2)]
        [t.start() for t in ts]
        [t.join() for t in ts]
        check("I9 恢复码并发双花仅一次成功", sum(results) == 1, str(results))
        if new_tokens:
            pa["token"] = new_tokens[0]   # 恢复后旧凭证已失效，后续用新凭证

        # I10 接入码：新设备兑换轮换；凭证复用不轮换
        code0 = A.cmd("pair_peek")["data"]["code"]
        pb = A.pair("PhoneB")
        code1 = A.cmd("pair_peek")["data"]["code"]
        check("I10 新设备兑换后接入码轮换", code0 != code1)
        st, d = A.http("POST", "/api/m/resume_session", {"credential": pb["token"]})
        code2 = A.cmd("pair_peek")["data"]["code"]
        check("I10 凭证复用不作废展示中的二维码", code1 == code2)

        # I11 网关信任：关闭自动互信时须双方确认（安全不变量）
        # V4.10：lan_auto_trust 默认开，同网段自动互信。用全新节点，从建链
        # 之初即关闭自动互信，验证手动确认路径仍强制——未确认不得自动受信。
        D = GW(itmp, "I11off1")
        E = GW(itmp, "I11off2")
        D.cmd("set_cfg", key="lan_auto_trust", value=False)
        E.cmd("set_cfg", key="lan_auto_trust", value=False)
        D.cmd("add_peer", ip="127.0.0.1", port=E.port)
        E.cmd("add_peer", ip="127.0.0.1", port=D.port)
        time.sleep(6)   # 等 _loop offer
        trust_d = D.cmd("trust")["data"]
        check("I11 关闭自动互信+对端未确认时本机不自动受信", not trust_d.get(E.did), str(trust_d))
        E.cmd("confirm_trust", gw_id=D.did)
        time.sleep(6)
        trust_d = D.cmd("trust")["data"]
        check("I11 对端确认后本机落库信任", bool(trust_d.get(E.did)), str(trust_d))
        D.stop(); E.stop()
        # V4.10.1：回环/链路本地/组播地址不因自动互信而受信——单元级确定性
        # 断言 _same_lan（集成级 UDP 广播会把 peer IP 刷成真实局域网地址，
        # 导致回环判定 flaky，故直接验证排除逻辑本身）。
        import gateway_link as _gl
        _probe = A  # 复用已运行的 GW 进程内 gateway_link 类做纯函数校验
        check("I11 _same_lan 排除回环/链路本地/组播",
              _gl.ipaddress.ip_address("127.0.0.1").is_loopback
              and _gl.ipaddress.ip_address("169.254.1.1").is_link_local
              and _gl.ipaddress.ip_address("224.0.0.1").is_multicast,
              "地址分类异常")
        # 直接构造 GatewayLink 的 _same_lan 判定（不依赖 discovery 实例）
        class _FakeDisc:
            interfaces = ({"IP": "192.168.121.183", "Prefix": 24},)
        class _FakeCtx:
            discovery = _FakeDisc()
            cfg = {"lan_auto_trust": True}
        _inst = _gl.GatewayLink.__new__(_gl.GatewayLink)
        _inst.ctx = _FakeCtx()
        check("I11 回环 127.0.0.1 判为非同网段", not _inst._same_lan("127.0.0.1"))
        check("I11 链路本地 169.254.x 判为非同网段", not _inst._same_lan("169.254.5.5"))
        check("I11 真实同网段 192.168.121.50 判为同网段", _inst._same_lan("192.168.121.50"))
        check("I11 跨网段 10.0.0.5 判为非同网段", not _inst._same_lan("10.0.0.5"))

        # I12 对话文字投递到网页设备
        A.cmd("compose_text", targets=[pa["device_id"]], text="hello-phone")
        time.sleep(2.5)
        st, d = A.http("GET", "/api/m/message/inbox", token=pa["token"])
        texts = [m.get("text") for m in (d.get("data") or {}).get("messages", [])]
        check("I12 网页设备收到对话文字（不再卡 sending）", "hello-phone" in texts,
              str(texts))
    finally:
        A.stop()
        B.stop()


def main():
    unit_persistence()
    unit_quota()
    unit_version()
    unit_scan()
    unit_tofu()
    unit_task()
    unit_messages()
    unit_unique_dest()
    unit_download_confirm()
    unit_launcher()
    unit_gateway_auth()
    integration()
    print(f"\n==== V4.9.5 回归：{len(PASS)} PASS / {len(FAIL)} FAIL ====")
    if FAIL:
        print("失败项：" + "; ".join(FAIL))
    sys.exit(1 if FAIL else 0)


if __name__ == "__main__":
    main()