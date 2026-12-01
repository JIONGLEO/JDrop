# -*- coding: utf-8 -*-
"""V4.7.2 安全回归：V47-04 file_id 穿越 / V47-05 JSON 上限 / V47-06 单文件护栏。

对本机实例发真实 HTTP 请求，验证修复生效。仅回环，不对外网。
"""
import sys, pathlib, json, time, threading, socket
import urllib.request, urllib.error

BASE = pathlib.Path(r"E:\JDrop_V4.7.2")
sys.path.insert(0, str(BASE / "src"))
import lan_drop as app

PORT = 8765
FAIL = []

def check(name, cond, detail=""):
    print(("OK   " if cond else "FAIL ") + name + ("  " + str(detail) if detail else ""))
    if not cond:
        FAIL.append(name)

def req(method, path, body=b"", headers=None, timeout=6):
    r = urllib.request.Request(f"http://127.0.0.1:{PORT}{path}", data=body,
                               method=method, headers=headers or {})
    try:
        with urllib.request.urlopen(r, timeout=timeout) as resp:
            return resp.status, resp.read()[:300]
    except urllib.error.HTTPError as e:
        try:
            return e.code, e.read()[:300]
        except Exception:
            # 服务端 close_connection=True 会截断响应体，状态码仍然有效
            return e.code, b"<body truncated by server close>"
    except Exception as e:
        return None, str(e)[:160]

cfg = app.load_config()
share = pathlib.Path(cfg["share_dir"]).resolve()
print("share_dir:", share)

# 基线：服务存活
code, _ = req("GET", "/api/resume?task_id=t&file_id=validid123&size=1&sha=z")
check("baseline service alive", code == 200, code)

# ---- V47-04：resume 查询 file_id 穿越必须被拒 ----
for evil in ["../../../evil", "a/../../b", "..%2F..%2Fevil", "x\\y", "a\x00b", "x"*80]:
    code, body = req("GET", "/api/resume?task_id=t&file_id=" + urllib.parse.quote(evil) + "&size=1&sha=z")
    check(f"resume rejects file_id {evil[:24]!r}", code in (400, 403, 422), f"{code} {body[:80]}")

# 合法 id 仍放行
code, _ = req("GET", "/api/resume?task_id=t&file_id=abc-123_X&size=1&sha=z")
check("resume accepts legal file_id", code == 200, code)

# ---- V47-04：upload 穿越必须被拒，且共享目录外无残留 ----
outside = share.parent / "_v471_outside_probe"
outside.mkdir(exist_ok=True)
before_outside = set(p.name for p in outside.iterdir())
for evil in ["../_v471_outside_probe/evil", "../../_v471_outside_probe/evil2", "a/../../b"]:
    code, body = req("POST", "/upload", b"A"*32, {
        "X-File-Id": evil, "X-From-Id": "probe", "X-From": "probe",
        "X-File-Name": "a.txt", "X-Size": "32", "Content-Length": "32"})
    check(f"upload rejects file_id {evil[:30]!r}", code in (400, 403, 422), f"{code} {body[:90]}")
leaked = set(p.name for p in outside.iterdir()) - before_outside
check("no .part written outside share_dir", not leaked, leaked)
for p in outside.iterdir():
    if p.name not in before_outside:
        p.unlink()
try:
    outside.rmdir()
except OSError:
    pass
stray = [p.name for p in share.glob(".*.part") if ".." in p.name]
check("no traversal .part in share_dir", not stray, stray)

# ---- V47-05：四处 JSON 接口超大 Content-Length 必须立即拒绝，不阻塞 ----
JSON_ROUTES = ["/api/request", "/api/request/callback", "/recall",
               "/api/recall/confirm", "/api/message", "/api/message/receipt",
               "/api/message/recall", "/api/folder-manifest"]
for route in JSON_ROUTES:
    t0 = time.time()
    code, body = req("POST", route, b"", {"Content-Length": "500000000"}, timeout=6)
    dt = time.time() - t0
    check(f"{route} huge body rejected fast", dt < 3.0 and code != 200, f"{dt:.2f}s code={code} {body[:70]}")

# 正常小 JSON 仍可解析（不因新校验误伤）
code, body = req("POST", "/api/message", json.dumps({"message_id": ""}).encode(),
                 {"Content-Type": "application/json"})
check("legal small JSON still parsed", code is not None and code != 500, f"{code} {body[:90]}")

# 恰好超 256KB 的合法 JSON 必须被拒
big = json.dumps({"message_id": "x", "text": "a" * (256 * 1024)}).encode()
t0 = time.time()
code, body = req("POST", "/api/message", big, {"Content-Type": "application/json"})
check("over-limit JSON rejected", time.time() - t0 < 3.0 and code != 200, f"{code} {body[:80]}")

# ---- V47-06：单文件护栏（开放模式声明超限必须拒） ----
cfg2 = dict(cfg)
q = app.QuotaManager(cfg2)
ok, code_, msg, used = q.reserve("probe-huge", 30 * 1024 ** 3)
check("quota rejects 30GB single file", not ok and code_ == "BAD_REQUEST", f"{code_} {msg}")
ok, code_, msg, used = q.reserve("probe-ok", 1024)
check("quota accepts 1KB", ok, f"{code_} {msg}")
q.release("probe-ok")

# ---- 服务在全部攻击后仍存活 ----
code, _ = req("GET", "/api/resume?task_id=t&file_id=validid123&size=1&sha=z")
check("service alive after all probes", code == 200, code)

print("\nFAILURES:", len(FAIL), FAIL)
sys.exit(1 if FAIL else 0)
