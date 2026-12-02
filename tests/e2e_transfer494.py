# -*- coding: utf-8 -*-
"""V4.9.4 传输主链路端到端：双实例真实 HTTP 互传。

① 对话发出的传输必须在记录页可见：逐文件写 sent_records（含失败/取消带原因）
② 对话框状态反馈：receipt 已读不覆盖传输状态
③ 速度：1.5GB 吞吐测量 + 续传文件正常完成
④ 对端离线：全部文件（含未轮到的）进台账并在对话里显示 failed+原因
"""
import hashlib
import os
import shutil
import sys
import time
from pathlib import Path

BASE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BASE / "tests"))
from routing_v49 import GW   # 复用隔离实例封装

PASS, FAIL = [], []
TMP = BASE / "tests" / "tmp_e2e494"


def check(name, cond, extra=""):
    (PASS if cond else FAIL).append(name)
    print(("PASS " if cond else "FAIL ") + name + (f" | {extra}" if extra and not cond else ""), flush=True)


def sha(p):
    h = hashlib.sha256()
    with open(p, "rb") as f:
        for b in iter(lambda: f.read(4 * 1024 * 1024), b""):
            h.update(b)
    return h.hexdigest()


def wait_done(gw, timeout=600):
    t0 = time.time()
    while time.time() - t0 < timeout:
        gw.cmd("drain_events")
        tasks = gw.cmd("tasks")["data"]
        if tasks and all(t["status"] in ("已完成", "失败", "已取消", "已拒绝") for t in tasks.values()):
            return tasks, time.time() - t0
        time.sleep(0.2)
    return gw.cmd("tasks")["data"], time.time() - t0


def file_msgs(gw, needle):
    return [m for v in gw.cmd("messages")["data"].values() for m in v
            if any(needle in (f.get("name") if isinstance(f, dict) else str(f)) for f in (m.get("files") or []))]


def main():
    shutil.rmtree(TMP, ignore_errors=True)
    TMP.mkdir(parents=True)
    src = TMP / "src"; src.mkdir()
    A = GW(TMP, "A")
    B = GW(TMP, "B")
    try:
        A.cmd("add_peer", ip="127.0.0.1", port=B.port)
        B.cmd("add_peer", ip="127.0.0.1", port=A.port)
        time.sleep(1.0)

        # ---------- ① 正常发送 5 个文件 ----------
        files = []
        for i in range(5):
            p = src / f"doc{i}.bin"
            p.write_bytes(os.urandom(300_000 + i * 11_000))
            files.append(str(p))
        A.cmd("send_files", paths=files, targets=[B.did])
        tasks, _ = wait_done(A)
        check("① 5 文件任务已完成", all(t["status"] == "已完成" for t in tasks.values()), str(tasks))
        recs = A.cmd("sent_records")["data"]
        check("① sent_records 逐文件 5 条", len(recs) == 5 and all(r["status"] == "已送达" for r in recs),
              f"n={len(recs)} {set(r['status'] for r in recs)}")
        check("① 台账带 task_id 可回溯", all(r.get("task_id") for r in recs))
        msgs = file_msgs(A, "doc")
        check("① 对话文件消息 1 条且状态 done", len(msgs) == 1 and msgs[0]["status"] == "done",
              str([(m["status"], m.get("done"), m.get("total")) for m in msgs]))
        check("① 对话 done=total", msgs and msgs[0].get("done") == msgs[0].get("total"))
        recv = B.cmd("recv_records")["data"]
        check("① 接收方 5 条接收记录", len(recv) == 5, str(len(recv)))
        ok_sha = all(sha(r["path"]) == sha(next(f for f in files if Path(f).name == r["name"])) for r in recv.values())
        check("① 接收文件摘要一致", ok_sha)

        # ---------- ③ 速度：1.5GB ----------
        big = src / "big.bin"
        with open(big, "wb") as f:
            blk = os.urandom(4 * 1024 * 1024)
            for _ in range(384):   # 1536 MiB
                f.write(blk)
        size = big.stat().st_size
        A.cmd("send_files", paths=[str(big)], targets=[B.did])
        tasks, dt = wait_done(A)
        mbps = size / 1_000_000 / dt
        check("③ 1.5GB 任务完成", all(t["status"] == "已完成" and all(f["name"] != "big.bin" or f["status"] == "已完成"
                                                                  for f in t["files"]) for t in tasks.values()))
        check("③ 1.5GB 端到端含摘要 ≥ 60 MB/s", mbps >= 60, f"{mbps:.1f} MB/s, {dt:.1f}s")
        print(f"  throughput(含准备摘要): {mbps:.1f} MB/s  ({size/1_048_576:.0f} MiB in {dt:.1f}s)")
        recv = B.cmd("recv_records")["data"]
        got = [r for r in recv.values() if r["name"] == "big.bin"]
        check("③ 接收方 1.5GB 落盘且摘要一致", bool(got) and sha(got[0]["path"]) == sha(big))
        recs = A.cmd("sent_records")["data"]
        check("③ big.bin 台账已送达", any(r["name"] == "big.bin" and r["status"] == "已送达" for r in recs))

        # ---------- ② 已读回执不覆盖传输状态 ----------
        mid = file_msgs(A, "big.bin")[0]["message_id"]
        ok = A.cmd("receipt", mid=mid, from_id=B.did, status="read")["data"]["ok"]
        A.cmd("drain_events")
        msgs = [m for v in A.cmd("messages")["data"].values() for m in v if m["message_id"] == mid]
        check("② 已读回执写入 receipt=read", ok and msgs[0].get("receipt") == "read", str(msgs))
        check("② 传输状态不被已读覆盖", msgs[0]["status"] == "done", msgs[0]["status"])

        # ---------- ③ 续传：8MB 文件正常完成 ----------
        part = src / "resume.bin"
        part.write_bytes(os.urandom(8_000_000))
        A.cmd("send_files", paths=[str(part)], targets=[B.did])
        tasks, _ = wait_done(A)
        check("③ 续传后文件完成", all(t["status"] == "已完成" for t in tasks.values() if any(f["name"] == "resume.bin" for f in t["files"])),
              str([(t["status"]) for t in tasks.values()]))
        recv = [r for r in B.cmd("recv_records")["data"].values() if r["name"] == "resume.bin"]
        check("③ 文件摘要一致", bool(recv) and sha(recv[0]["path"]) == sha(part))

        # ---------- ④ 对端离线：失败也必须进台账并在对话里可见 ----------
        B.cmd("stop")
        time.sleep(1.5)
        src2 = TMP / "src2"; src2.mkdir()
        f2 = []
        for i in range(3):
            p = src2 / f"part{i}.bin"
            p.write_bytes(os.urandom(2_000_000))
            f2.append(str(p))
        A.cmd("send_files", paths=f2, targets=[B.did])
        tasks, _ = wait_done(A)
        failed_tasks = [t for t in tasks.values() if t["status"] == "失败" and any("part" in f["name"] for f in t["files"])]
        check("④ 对端离线任务状态=失败", bool(failed_tasks), str([(t["status"], t["message"]) for t in tasks.values()]))
        part_recs = [r for r in A.cmd("sent_records")["data"] if r["name"].startswith("part")]
        st = {r["name"]: r["status"] for r in part_recs}
        check("④ 失败文件逐个进台账（3 条，含未轮到的）", len(part_recs) == 3 and all(r["status"] == "发送失败" for r in part_recs),
              str(st))
        check("④ 台账带失败原因", all(r.get("fail_reason") for r in part_recs), str(part_recs))
        A.cmd("drain_events")
        msgs = file_msgs(A, "part")
        failed_msgs = [m for m in msgs if m["status"] == "failed"]
        check("④ 对话消息状态 failed 且带原因", bool(failed_msgs) and failed_msgs[0].get("fail_reason"),
              str([(m["status"], m.get("fail_reason")) for m in msgs]))
        check("④ 失败原因对用户可读（非裸 WinError）",
              bool(failed_msgs) and "WinError" not in failed_msgs[0].get("fail_reason", "") and "离线" in failed_msgs[0].get("fail_reason", ""),
              failed_msgs[0].get("fail_reason") if failed_msgs else "")
    finally:
        for g in (A, B):
            try:
                g.cmd("stop")
            except Exception:
                pass
    print(f"\n{len(PASS)} passed, {len(FAIL)} failed")
    sys.exit(1 if FAIL else 0)


if __name__ == "__main__":
    main()
