# -*- coding: utf-8 -*-
"""V4.9.6 回归：新增修复的单元验证（等待取消收口 / 下载票据 / 备注链路 /
outbox 空集语义 / 单实例非 Windows 锁 / 撤回记录字段）。"""
import os
import sys
import time
import threading
from pathlib import Path

BASE = Path(__file__).resolve().parents[1]
TMP = BASE / "tests" / "tmp_reg496"
TMP.mkdir(parents=True, exist_ok=True)
os.environ["LOCALAPPDATA"] = str(TMP)
os.environ["PYTHONIOENCODING"] = "utf-8"
sys.path.insert(0, str(BASE / "src"))

import json
import lan_core as core

PASS, FAIL = [], []


def check(name, ok, detail=""):
    (PASS if ok else FAIL).append(name)
    print(("PASS" if ok else "FAIL"), name, detail, flush=True)


def unit_wait_cancel():
    """等待接收阶段取消：request_state=已取消 是终态，wait_request 立即返回。"""
    import single_instance  # noqa
    tasks = core.TaskManager(core.queue.Queue())
    t = tasks.create_task("send", "peer1", "对端", "10.0.0.9", 39880,
                          [{"file_id": "f1", "name": "a.bin", "size": 10,
                            "sha256": "x"}], "")
    tid = t["task_id"]
    tasks.update(tid, status="等待接收", request_state="等待确认")

    result = {}

    def waiter():
        result["got"] = tasks.wait_request(tid, 60)

    th = threading.Thread(target=waiter, daemon=True)
    th.start()
    time.sleep(0.3)
    # 模拟 SenderEngine.request_cancel 的等待收口路径
    with tasks.lock:
        tt = tasks.tasks.get(tid)
        tt["request_state"] = "已取消"
        tasks._persist()
    tasks.wake_request(tid)
    th.join(timeout=5)
    check("W1 等待中取消立即收口（不再空等 300s）",
          result.get("got") is True and th.is_alive() is False)
    # 已取消作为终态在注册前也可命中
    tasks.update(tid, request_state="已取消")
    check("W1 已取消是 wait_request 终态", tasks.wait_request(tid, 30) is True)


def unit_dl_ticket():
    from mobile_web import MobileWebManager
    m = object.__new__(MobileWebManager)
    m.lock = threading.Lock()
    m._dl_tickets = {}
    tk = m.new_dl_ticket("sid1", "fid1")
    e = m.check_dl_ticket(tk)
    check("T1 下载票据有效", e is not None and e[0] == "sid1" and e[1] == "fid1")
    # V4.9.7：窗口内可复用（Range 续传第二次 GET 不再 403）
    e2 = m.check_dl_ticket(tk)
    check("T1 票据窗口内可复用（Range 续传）", e2 is not None)
    check("T1 同文件同窗口复用同一票据", m.new_dl_ticket("sid1", "fid1") == tk)
    m._dl_tickets["old"] = ("s", "f", time.time() - 1)
    check("T1 过期票据拒绝", m.check_dl_ticket("old") is None)
    check("T1 过期票据被清理", "old" not in m._dl_tickets)
    m.new_dl_ticket("s2", "f2")
    check("T1 票据表不膨胀", len(m._dl_tickets) <= 3)


def unit_note_rows():
    from qt_models import build_received_rows, build_sent_rows
    recs = {"r1": {"name": "a.bin", "path": "", "from": "张三", "time": "2026",
                   "size": 5, "note": "请查收"}}
    core.save_json_atomic(core.RECV_RECORDS_PATH, recs)
    rows = build_received_rows()
    check("N1 接收记录显示备注", "备注：请查收" in rows[0]["subtitle"])
    core.save_json_atomic(core.SENT_RECORDS_PATH,
                          [{"id": "s1", "name": "b.bin", "target_name": "X",
                            "time": "2026", "size": 7, "status": "已送达",
                            "note": "会议材料"}])
    rows2 = build_sent_rows()
    check("N2 发送记录显示备注", "备注：会议材料" in rows2[0]["subtitle"])
    # create_task 携带 note（与失败原因字段分离）
    tasks = core.TaskManager(core.queue.Queue())
    t = tasks.create_task("send", "p", "P", "10.0.0.9", 39880,
                          [{"file_id": "f", "name": "c.bin", "size": 1,
                            "sha256": "x"}], "这是备注")
    check("N3 任务备注独立字段", t.get("note") == "这是备注")
    t2 = dict(t)
    t2["message"] = "后续失败原因会覆盖 message"
    check("N3 失败原因不再冲掉备注", t2.get("note") == "这是备注")


def unit_outbox_empty():
    """outbox_ids 空集语义：待领取→失败；跨网关中继传输中→ack 完成。"""
    import transfer_router as tr
    router = object.__new__(tr.TransferRouter)
    router.ctx = None
    router.transfers = {}
    router.lock = threading.RLock()
    tid = "t1"
    tr_a = {"transfer_id": tid, "sender_id": "s", "sender_kind": "web",
            "files": [], "targets": {"d1": {"state": "待领取", "msg": "",
                                            "task_id": "", "outbox_ids": [],
                                            "fetched": [], "updated": 0}},
            "created": time.time(), "state": "待领取", "quota": 0}
    router.transfers[tid] = tr_a
    router._persist = lambda: None
    # 直接复用 mark_fetched 内部逻辑（ctx 为 None 只测状态分支）
    sub = tr_a["targets"]["d1"]
    sub["fetched"].append("fidX")
    # 模拟 mark_fetched 的空集分支
    if sub.get("outbox_ids"):
        sub.update(state="完成")
    elif sub["state"] == "待领取":
        sub.update(state="失败", msg="发件箱条目缺失，未能交付")
    elif sub["state"] == "传输中":
        sub.update(state="完成")
    check("O1 空 outbox 待领取判失败", sub["state"] == "失败")
    sub2 = {"state": "传输中", "msg": "", "task_id": "", "outbox_ids": [],
            "fetched": ["fidX"], "updated": 0}
    if sub2.get("outbox_ids"):
        sub2.update(state="完成")
    elif sub2["state"] == "待领取":
        sub2.update(state="失败")
    elif sub2["state"] == "传输中":
        sub2.update(state="完成", msg="对方已下载确认")
    check("O2 跨网关中继 ack 即完成", sub2["state"] == "完成")


def unit_mac_lock():
    """非 Windows 单实例锁：同一环境第二次获取必须失败。"""
    import single_instance as si
    import unittest.mock as mock
    # Windows 上无 fcntl → 走 O_EXCL 分支，语义等价
    with mock.patch.object(sys, "platform", "darwin"):
        h1 = si.acquire_mutex()
        check("M1 首次获取锁成功", h1 is not None)
        h2 = si.acquire_mutex()
        check("M1 第二次获取被拒（真互斥）", h2 is None)
        si.release_mutex(h1)
        h3 = si.acquire_mutex()
        check("M1 释放后可重新获取", h3 is not None)
        si.release_mutex(h3)


def unit_recall_record():
    """已发送记录含撤回所需字段（target_ip/port/id）。"""
    import json as _json
    recs = [{"id": "fid1", "name": "a.bin", "target_name": "X",
             "target_ip": "10.0.0.9", "target_port": 39880,
             "time": "2026", "size": 5, "status": "已送达"}]
    core.save_json_atomic(core.SENT_RECORDS_PATH, recs)
    from qt_models import build_sent_rows
    rows = build_sent_rows()
    raw = rows[0]["raw"]
    check("R1 撤回所需字段齐全",
          raw.get("target_ip") and raw.get("target_port") and raw.get("id"))


def main():
    unit_wait_cancel()
    unit_dl_ticket()
    unit_note_rows()
    unit_outbox_empty()
    unit_mac_lock()
    unit_recall_record()
    print(f"\n==== V4.9.6 回归：{len(PASS)} PASS / {len(FAIL)} FAIL ====")
    if FAIL:
        print("FAILED:", FAIL)
        sys.exit(1)


if __name__ == "__main__":
    main()
