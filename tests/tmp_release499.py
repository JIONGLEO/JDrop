# -*- coding: utf-8 -*-
"""创建 GitHub Release v4.9.9 并上传全部资产 + source.zip。"""
import json
import subprocess
import urllib.request
from pathlib import Path

BASE = Path(__file__).resolve().parents[1]
REPO = "JIONGLEO/JDrop"
TAG = "v4.9.9"


def token():
    out = subprocess.run(["git", "credential", "fill"],
                         input="protocol=https\nhost=github.com\n\n",
                         capture_output=True, text=True, cwd=str(BASE)).stdout
    for line in out.splitlines():
        if line.startswith("password="):
            return line[len("password="):]
    raise SystemExit("no credential")


TOK = token()


def api(method, url, data=None, ctype="application/json; charset=utf-8"):
    req = urllib.request.Request(url, data=data, method=method, headers={
        "Authorization": f"Bearer {TOK}",
        "Accept": "application/vnd.github+json",
        "User-Agent": "JDrop-Release",
        "Content-Type": ctype,
    })
    with urllib.request.urlopen(req, timeout=900) as r:
        body = r.read().decode("utf-8")
        return json.loads(body) if body else None


notes = (BASE / "build" / "release_notes_v499.md").read_text(encoding="utf-8")
payload = json.dumps({"tag_name": TAG,
                      "name": "JDrop V4.9.9 · 品牌统一 + 界面质量",
                      "body": notes, "draft": False,
                      "prerelease": False}).encode("utf-8")
rel = api("POST", f"https://api.github.com/repos/{REPO}/releases", payload)
rid = rel["id"]
print("RELEASE", rel["html_url"])

subprocess.run(["git", "archive", "--format=zip", "HEAD", "-o", "dist/source.zip"],
               cwd=str(BASE), check=True)
assets = ["JDrop.exe", "JDropLauncher.exe", "JDrop_V4.9.9_Setup.exe",
          "JDrop_V4.9.9_macOS_arm64.zip", "JDrop_V4.9.9_macOS_x86_64.zip",
          "SHA256SUMS.txt", "source.zip"]
for name in assets:
    data = (BASE / "dist" / name).read_bytes()
    res = api("POST",
              f"https://uploads.github.com/repos/{REPO}/releases/{rid}/assets?name={name}",
              data, ctype="application/octet-stream")
    print("UPLOADED", name, res.get("size"), res.get("state"))

rel = api("GET", f"https://api.github.com/repos/{REPO}/releases/tags/{TAG}")
for a in rel["assets"]:
    print("ASSET", a["name"], a["size"], a["state"])
print("RELEASE_OK")