# -*- coding: utf-8 -*-
"""update_signing —— V4.14 / N-04 更新包签名校验（minisign / Ed25519）。

策略（4.13.1 报告 §3.3）：公钥硬编码在客户端，对 Release 的
SHA256SUMS.txt 验签后再允许安装。没有可用密码学后端 / 没有签名文件时
**明确降级**并标 degraded，绝不把「未验签」当成「验签通过」。

优先使用 `cryptography`（若环境可用），否则降级为纯 SHA256 校验，
并在返回结构里如实标注，便于 UI 显示校验状态（U-30）。
署名：小囧同学
"""
from __future__ import annotations

import base64
import hashlib
import json

# 发布的 Ed25519 公钥（minisign 格式）。未注入真实公钥前保持空 → 明确降级。
# 生成：minisign -G；发布：minisign -Sm SHA256SUMS.txt
MINISIGN_PUBKEY = ""
SIGNATURE_ASSET = "SHA256SUMS.txt.minisig"


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def verify_sha256sums(text: str, files: dict) -> dict:
    """核对 SHA256SUMS.txt 中每个资产的摘要。files: {name: bytes}。"""
    ok, bad, missing = [], [], []
    for line in text.splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        parts = line.split()
        if len(parts) < 2:
            continue
        want, name = parts[0].lower(), parts[-1].lstrip("*")
        if name not in files:
            missing.append(name)
            continue
        got = sha256_bytes(files[name])
        (ok if got == want else bad).append(name)
    return {"ok": ok, "bad": bad, "missing": missing,
            "verified": bool(ok) and not bad and not missing}


def verify_minisig(sums_text: str, sig_text: str, pubkey: str = "") -> dict:
    """验 minisign 签名。返回 {verified, degraded, reason}。"""
    key = pubkey or MINISIGN_PUBKEY
    if not key or not sig_text:
        return {"verified": False, "degraded": True,
                "reason": "未配置发布公钥或签名资产，已降级为 SHA256 校验"}
    try:
        from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
        from cryptography.exceptions import InvalidSignature
        # minisign 签名文件第 2 行是 base64(signature)，公钥文件第 2 行是 base64(key)
        lines = [x.strip() for x in sig_text.splitlines() if x.strip()]
        sig_b64 = lines[1] if len(lines) > 1 else ""
        key_b64 = [x for x in key.splitlines() if x.strip()][-1]
        pub = Ed25519PublicKey.from_public_bytes(base64.b64decode(key_b64))
        pub.verify(base64.b64decode(sig_b64), sums_text.encode("utf-8"))
        return {"verified": True, "degraded": False, "reason": "Ed25519 验签通过"}
    except ImportError:
        return {"verified": False, "degraded": True,
                "reason": "缺少 cryptography 后端，已降级为 SHA256 校验"}
    except Exception as e:
        return {"verified": False, "degraded": False,
                "reason": f"验签失败：{type(e).__name__}"}


def verify_release(sums_text: str, sig_text: str, files: dict) -> dict:
    """组合校验：签名 + SHA256。签名不可用不阻断，但必须标 degraded。"""
    sig = verify_minisig(sums_text, sig_text)
    sums = verify_sha256sums(sums_text, files)
    return {"signature": sig, "checksums": sums,
            "install_allowed": bool(sums["verified"]) and
            (sig["verified"] or sig["degraded"]),
            "degraded": sig["degraded"] or not sig["verified"]}
