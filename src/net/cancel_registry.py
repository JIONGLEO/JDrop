# -*- coding: utf-8 -*-
"""V5.3 / C-01~C-05：接收端取消登记、跨机取消通知与撤回回调。"""

from __future__ import annotations

import json
import threading
import time
import urllib.parse

from core.state_machine import CANCELS, RECALLS, CancelToken, RECALL_EXPIRED

ACTIVE_UPLOADS: dict = {}     # key -> {"token": CancelToken, "keys": set, ...}
_LOCK = threading.RLock()


def _norm_keys(task_id: str = "", file_id: str = "") -> set:
    return {str(k) for k in (task_id, file_id) if k}


def register_upload(task_id: str, file_id: str, view_key: str,
                    on_cancel=None) -> CancelToken:
    """登记在途接收；返回取消令牌，供读循环检查。"""
    keys = _norm_keys(task_id, file_id)
    tok = CancelToken(task_id or file_id)
    with _LOCK:
        ACTIVE_UPLOADS[view_key] = {
            "token": tok, "keys": keys, "task_id": task_id,
            "file_id": file_id, "on_cancel": on_cancel,
            "started": time.monotonic(),
        }
    return tok


def unregister_upload(view_key: str):
    with _LOCK:
        ACTIVE_UPLOADS.pop(view_key, None)


def cancelled_token(task_id: str = "", file_id: str = "") -> CancelToken | None:
    keys = _norm_keys(task_id, file_id)
    with _LOCK:
        for e in ACTIVE_UPLOADS.values():
            if e["keys"] & keys:
                return e["token"]
    return None


def cancel_active(task_id: str = "", file_id: str = "",
                  reason: str = "receiver_stop") -> dict:
    """取消本机匹配的全部在途接收（幂等）。返回取消数量与原因。"""
    keys = _norm_keys(task_id, file_id)
    hits = []
    with _LOCK:
        for vk, e in list(ACTIVE_UPLOADS.items()):
            if e["keys"] & keys:
                e["token"].cancel(reason)
                hits.append((vk, e))
    for vk, e in hits:
        fn = e.get("on_cancel")
        if fn:
            try:
                fn(vk)
            except Exception:
                pass
    return {"cancelled": len(hits), "reason": reason}


def cancel_remote(target_ip: str, target_port: int, payload: dict,
                  timeout: float = 3.0) -> dict:
    """向对端 POST /api/transfer/cancel；旧对端 404 时安全降级。"""
    if not target_ip or not target_port:
        return {"ok": False, "reason": "no_target"}
    body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    try:
        import http.client
        conn = http.client.HTTPConnection(str(target_ip), int(target_port),
                                          timeout=timeout)
        conn.request("POST", "/api/transfer/cancel", body=body,
                     headers={"Content-Type": "application/json",
                              "Content-Length": str(len(body))})
        resp = conn.getresponse()
        raw = resp.read(65536)
        conn.close()
        if resp.status == 404:
            return {"ok": False, "reason": "legacy_peer", "status": 404}
        data = json.loads(raw.decode("utf-8", errors="replace")) if raw else {}
        return {"ok": resp.status < 400 and bool(data.get("ok")),
                "status": resp.status, "data": data}
    except Exception as e:
        return {"ok": False, "reason": str(e)[:120]}


def recall_callback(target_ip: str, target_port: int, result: dict,
                    timeout: float = 3.0) -> bool:
    """C-05：把撤回最终状态回传发送方。"""
    if not target_ip or not target_port:
        return False
    body = json.dumps(result, ensure_ascii=False).encode("utf-8")
    try:
        import http.client
        conn = http.client.HTTPConnection(str(target_ip), int(target_port),
                                          timeout=timeout)
        conn.request("POST", "/api/recall/callback", body=body,
                     headers={"Content-Type": "application/json",
                              "Content-Length": str(len(body))})
        resp = conn.getresponse()
        resp.read(65536)
        conn.close()
        return resp.status < 400
    except Exception:
        return False


def sweep_expired_recalls(event_queue=None) -> int:
    expired = RECALLS.sweep()
    for e in expired:
        if event_queue is not None:
            event_queue.put({"type": "recall_result", "file_id": e["file_id"],
                             "state": RECALL_EXPIRED, "name": e.get("name", "")})
    return len(expired)

__all__ = [k for k in list(globals()) if not k.startswith("__")]
