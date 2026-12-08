# -*- coding: utf-8 -*-
"""V4.13.2 传输核心回归（不依赖 Qt / 不弹窗）。

覆盖本版新增与修复的关键路径：
  1. /api/upload/preflight 准入预检（accept / need_confirm）
  2. /upload 正常流式接收 + 摘要校验 + 原子改名
  3. 内容寻址续传：换 file_id/task_id 也能续上（旧实现必从 0 重传）
  4. 旧命名 . <file_id>.part 自动迁移
  5. /api/pause 暂停登记（读超时不判死的前提）
  6. 孤儿临时文件清扫
  7. 并发在线时磁盘预检不再双重扣减（直接单测预算函数）

运行：python tests/smoke_v4132.py
"""
from __future__ import annotations

import hashlib
import http.client
import json
import os
import queue
import sys
import threading
import time
import urllib.parse
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
import lan_core as core

PASS = []
FAIL = []


def check(name, cond, detail=""):
    (PASS if cond else FAIL).append(name)
    print(("  [OK]   " if cond else "  [FAIL] ") + name + (f"  <{detail}>" if detail and not cond else ""))


def post(port, path, body: bytes, headers: dict):
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=15)
    conn.putrequest("POST", path)
    for k, v in headers.items():
        conn.putheader(k, v)
    conn.putheader("Content-Length", str(len(body)))
    conn.endheaders()
    if body:
        conn.send(body)
    resp = conn.getresponse()
    raw = resp.read().decode("utf-8", "ignore")
    conn.close()
    try:
        return resp.status, json.loads(raw)
    except Exception:
        return resp.status, {"raw": raw}


def main():
    tmp = TemporaryDirectory()
    root = Path(tmp.name)
    share = root / "share"
    share.mkdir()

    # 数据文件全部指向临时目录，绝不碰真实用户数据
    for name in ("CONFIG_PATH", "SENT_RECORDS_PATH", "TASKS_PATH", "MESSAGES_PATH",
                 "GRANTS_PATH", "REQUESTS_PATH", "QUOTA_PATH", "RECV_RECORDS_PATH"):
        setattr(core, name, root / (name.lower() + ".json"))

    cfg = {
        "device_id": "test-device-0001",
        "share_dir": str(share),
        "receive_mode": "open",
        "quota_threshold_mb": 1,
        "single_file_max_gb": 20,
        "archive_by_category": False,
    }
    ctx = SimpleNamespace(
        cfg=cfg,
        host_name="测试机",
        event_queue=queue.Queue(),
        discovery=SimpleNamespace(interfaces=(), resolve_target=lambda pid: None),
        quota=core.QuotaManager(cfg, path=root / "quota.json"),
    )

    srv = core.StrictHTTPServer(("127.0.0.1", 0), core.make_handler(ctx))
    srv.daemon_threads = True
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    port = srv.server_address[1]
    print(f"server on 127.0.0.1:{port}  share={share}")

    def preflight(mode, size, sha=""):
        ctx.cfg["receive_mode"] = mode
        payload = json.dumps({
            "task_id": "t-pre", "from_id": "sender-x",
            "files": [{"name": "a.bin", "size": size, "sha256": sha}],
        }).encode()
        st, res = post(port, "/api/upload/preflight", payload,
                       {"Content-Type": "application/json"})
        ctx.cfg["receive_mode"] = "open"
        return st, (res.get("data") or {})

    # ---- 1. 预检 ----------------------------------------------------------
    print("\n[1] 准入预检")
    st, data = preflight("open", 4096)
    check("open 模式预检 accept", st == 200 and data.get("decision") == "accept", data)
    st, data = preflight("conditional", 5 * 1024 * 1024)   # 阈值 1MB，5MB 超限
    check("conditional 超阈值 → need_confirm", data.get("decision") == "need_confirm", data)
    st, data = preflight("open", 22 * 1024 ** 3)           # 超单文件 20GB 上限
    check("超单文件上限 → reject", data.get("decision") == "reject", data)

    # ---- 2. 正常上传 ------------------------------------------------------
    print("\n[2] 正常上传 + 摘要校验")
    blob = os.urandom(300 * 1024)
    sha = hashlib.sha256(blob).hexdigest()
    fid = "fid-normal-1"
    st, res = post(port, "/upload", blob, {
        "X-Task-Id": "task-1", "X-File-Id": fid, "X-File-Name": "normal.bin",
        "X-From": "tester", "X-From-Id": "sender-x", "X-Size": str(len(blob)),
        "X-Sha256": sha, "X-Resume": "0"})
    target = share / "normal.bin"
    check("上传返回 200", st == 200 and res.get("ok") is True, res)
    check("落盘内容一致", target.is_file() and target.read_bytes() == blob)
    check("临时文件已清理", not list(share.glob("*.part")))

    # ---- 3. 内容寻址续传（换 file_id / task_id） ---------------------------
    print("\n[3] 内容寻址续传（换 file_id 仍可续）")
    big = os.urandom(600 * 1024)
    bsha = hashlib.sha256(big).hexdigest()
    head, tail = big[:200 * 1024], big[200 * 1024:]
    part, meta = core.part_paths(share, "fid-old-ignored", bsha, len(big))
    part.write_bytes(head)
    core.save_json_atomic(meta, {"file_id": "fid-old-ignored", "task_id": "task-OLD",
                                 "name": "big.bin", "size": len(big), "sha256": bsha,
                                 "offset": len(head), "updated": time.time()})
    check("临时文件名内容寻址", part.name.startswith(core.PART_PREFIX), part.name)
    st, res = post(port, "/upload", tail, {
        "X-Task-Id": "task-NEW", "X-File-Id": "fid-NEW",
        "X-File-Name": "big.bin", "X-From": "tester", "X-From-Id": "sender-x",
        "X-Size": str(len(big)), "X-Sha256": bsha, "X-Resume": "1"})
    tgt = share / "big.bin"
    check("续传只收尾部即成功", st == 200 and res.get("ok") is True, res)
    check("续传后内容完整", tgt.is_file() and tgt.read_bytes() == big)

    # ---- 4. 旧命名迁移 ----------------------------------------------------
    print("\n[4] 旧命名自动迁移")
    blob2 = os.urandom(120 * 1024)
    s2 = hashlib.sha256(blob2).hexdigest()
    legacy_part = share / f". fid-legacy.part"
    legacy_meta = share / f". fid-legacy.part.meta"
    legacy_part.write_bytes(blob2[:50 * 1024])
    core.save_json_atomic(legacy_meta, {"file_id": "fid-legacy", "task_id": "task-L",
                                        "name": "legacy.bin", "size": len(blob2),
                                        "sha256": s2, "offset": 50 * 1024,
                                        "updated": time.time()})
    st, res = post(port, "/upload", blob2[50 * 1024:], {
        "X-Task-Id": "task-L2", "X-File-Id": "fid-legacy",
        "X-File-Name": "legacy.bin", "X-From": "tester", "X-From-Id": "sender-x",
        "X-Size": str(len(blob2)), "X-Sha256": s2, "X-Resume": "1"})
    lg = share / "legacy.bin"
    check("旧残留可续传", st == 200 and res.get("ok") is True, res)
    check("迁移后内容完整", lg.is_file() and lg.read_bytes() == blob2)
    check("旧命名文件已消失", not legacy_part.exists() and not legacy_meta.exists())

    # ---- 5. 暂停登记 ------------------------------------------------------
    print("\n[5] 暂停登记")
    st, _ = post(port, "/api/pause", json.dumps(
        {"task_id": "task-pause", "paused": True}).encode(),
        {"Content-Type": "application/json"})
    check("暂停声明被接受", st == 200)
    check("暂停表命中", core.is_paused("task-pause"))
    st, _ = post(port, "/api/pause", json.dumps(
        {"task_id": "task-pause", "paused": False}).encode(),
        {"Content-Type": "application/json"})
    check("恢复后撤销登记", not core.is_paused("task-pause"))
    core.mark_pause("task-expire", True, ttl=0.3)
    time.sleep(0.5)
    check("登记过期自动失效", not core.is_paused("task-expire"))

    # ---- 6. 孤儿清扫 ------------------------------------------------------
    print("\n[6] 孤儿临时文件清扫")
    stale = share / f"{core.PART_PREFIX}deadbeef-123.part"
    stale.write_bytes(b"x" * 10)
    old = time.time() - 8 * 24 * 3600
    os.utime(stale, (old, old))
    fresh = share / f"{core.PART_PREFIX}cafe-9.part"
    fresh.write_bytes(b"y" * 10)
    removed = core.sweep_part_files(share)
    check("过期残留被删除", not stale.exists() and removed >= 1, removed)
    check("新鲜临时文件保留", fresh.exists())

    # ---- 7. 磁盘预检不双重扣减 -------------------------------------------
    print("\n[7] 磁盘预检口径")
    ctx.cfg["receive_mode"] = "conditional"
    ctx.quota.reserve("inflight-1", 10 * 1024 * 1024, grant_ok=True)
    st, data = preflight("conditional", 1024)
    ctx.quota.release("inflight-1")
    check("在途预留不导致误判磁盘不足",
          data.get("decision") in ("accept", "need_confirm") and
          data.get("free_bytes", 0) > 1024, data.get("decision"))

    srv.shutdown()
    tmp.cleanup()

    print(f"\n结果：{len(PASS)} 通过，{len(FAIL)} 失败")
    if FAIL:
        print("失败项：" + "、".join(FAIL))
        return 1
    print("SMOKE_V4132_OK")
    return 0


if __name__ == "__main__":
    sys.exit(main())
