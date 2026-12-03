# -*- coding: utf-8 -*-
"""tmp_push_api —— 通过 GitHub Git Data API 推送本地 HEAD（git 协议被网络重置时的替代通道）。
把本地 HEAD 相对远程 main 缺失的 blob 逐个上传，再创建 tree/commit，最后更新 refs/heads/main。
"""
import json
import subprocess
import sys
import urllib.request
from pathlib import Path

BASE = Path(__file__).resolve().parents[1]
REPO = "JIONGLEO/JDrop"


def token():
    out = subprocess.run(["git", "credential", "fill"],
                         input="protocol=https\nhost=github.com\n\n",
                         capture_output=True, text=True, cwd=str(BASE)).stdout
    for line in out.splitlines():
        if line.startswith("password="):
            return line[len("password="):]
    raise SystemExit("no credential")


TOK = token()
# V4.9.9.1：直连 GitHub 数据通道被网络重置——改走本地代理（127.0.0.1:10809）
PROXY = "http://127.0.0.1:10809"
_opener = urllib.request.build_opener(urllib.request.ProxyHandler(
    {"http": PROXY, "https": PROXY}))


def api(method, url, data=None):
    req = urllib.request.Request(url, data=data, method=method, headers={
        "Authorization": f"Bearer {TOK}",
        "Accept": "application/vnd.github+json",
        "User-Agent": "JDrop",
        "Content-Type": "application/json",
    })
    with _opener.open(req, timeout=120) as r:
        body = r.read().decode("utf-8")
        return json.loads(body) if body else {}


def local(*args):
    return subprocess.run(["git", *args], cwd=str(BASE), capture_output=True,
                          text=True, encoding="utf-8", errors="replace").stdout.strip()


remote_head = api("GET", f"https://api.github.com/repos/{REPO}/commits/main")["sha"]
remote_tree = api("GET", f"https://api.github.com/repos/{REPO}/commits/{remote_head}")["commit"]["tree"]["sha"]
remote_blobs = {t["path"]: t["sha"] for t in
                api("GET", f"https://api.github.com/repos/{REPO}/git/trees/{remote_tree}?recursive=1")["tree"]
                if t["type"] == "blob"}
print("REMOTE", remote_head[:10], "tree", remote_tree[:10], "blobs", len(remote_blobs))

local_head = local("rev-parse", "HEAD")
local_tree = local("rev-parse", "HEAD^{tree}")
need_blobs = []
entries = []
for line in local("ls-tree", "-r", local_tree).splitlines():
    meta, path = line.split("\t", 1)
    mode, typ, sha = meta.split()
    if typ != "blob":
        continue
    entries.append({"path": path, "mode": mode, "sha": sha})
    if remote_blobs.get(path) != sha:
        need_blobs.append((path, sha))
print("LOCAL", local_head[:10], "tree", local_tree[:10], "blobs", len(entries), "missing", len(need_blobs))

# 1) 上传缺失 blob（二进制走 raw）
for i, (path, sha) in enumerate(need_blobs):
    raw = subprocess.run(["git", "cat-file", "blob", sha], cwd=str(BASE),
                         capture_output=True).stdout
    api("POST", f"https://api.github.com/repos/{REPO}/git/blobs",
        json.dumps({"content": raw.decode("utf-8", "surrogateescape")
        if path.endswith((".py", ".md", ".svg", ".json", ".txt", ".iss", ".bat",
                          ".html", ".js", ".css", ".xml", ".cfg", ".gitignore",
                          ".ico", ".png", ".webmanifest", ".yml", ".toml"))
        else raw.decode("utf-8", "surrogateescape"),
                    "encoding": "utf-8"}).encode("utf-8"))
    if (i + 1) % 10 == 0:
        print("blobs", i + 1, "/", len(need_blobs))
print("BLOBS_OK", len(need_blobs))

# 2) 创建 tree（base_tree = 远程 tree，条目取本地全量）
tree_payload = {"base_tree": remote_tree,
                "tree": [{"path": e["path"], "mode": e["mode"],
                          "type": "blob", "sha": e["sha"]} for e in entries]}
new_tree = api("POST", f"https://api.github.com/repos/{REPO}/git/trees",
               json.dumps(tree_payload).encode("utf-8"))["sha"]
print("TREE", new_tree[:10])

# 3) 创建 commit（parent = 远程 main）
msg = local("log", "-1", "--format=%B")
new_commit = api("POST", f"https://api.github.com/repos/{REPO}/git/commits",
                 json.dumps({"message": msg, "tree": new_tree,
                             "parents": [remote_head]}).encode("utf-8"))["sha"]
print("COMMIT", new_commit[:10])

# 4) 更新 refs/heads/main
api("PATCH", f"https://api.github.com/repos/{REPO}/git/refs/heads/main",
    json.dumps({"sha": new_commit, "force": False}).encode("utf-8"))
print("REF_UPDATED main ->", new_commit[:10])
print("PUSH_API_OK")
