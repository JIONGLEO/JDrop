# -*- coding: utf-8 -*-
"""device_registry —— V4.9 长期设备身份（规范 §4 / §10.4）。

身份三层分离：
- device_id：长期身份，服务端生成高熵随机 ID，离线不删除、不按 IP/UA/昵称合并；
- credential：长期凭证，服务端仅存 SHA256 哈希，吊销立即失效；
- session / pair_code：短期连接与一次性接入码，由 mobile_web 管理。

旧 sessions 迁移可重入：先备份 JSON，再为每条可验证旧凭证建立长期设备映射，
原子写入 schema_version；失败不清空数据，重跑不会重复建设备。

署名：小囧同学
"""
from __future__ import annotations

import hashlib
import secrets
import threading
import time
import uuid
from pathlib import Path

import lan_core as core

SCHEMA_VERSION = 1
DEVICES_PATH = core.user_data.data_dir() / "lan_drop_devices.json"
BACKUP_NAME = "lan_drop_mobile_sessions.v484.bak.json"


def _sha256_text(text: str) -> str:
    return hashlib.sha256(str(text).encode("utf-8")).hexdigest()


class DeviceRegistry:
    """长期设备目录。线程安全（单锁），持久化原子写。"""

    def __init__(self, path=None):
        self.path = Path(path) if path else DEVICES_PATH
        self.lock = threading.RLock()
        doc = core.load_json(self.path, {})
        if not isinstance(doc, dict) or doc.get("schema_version") != SCHEMA_VERSION:
            doc = {"schema_version": SCHEMA_VERSION, "devices": {}}
        self.doc = doc
        self.devices: dict = doc.setdefault("devices", {})

    # ---------------- 基础 ----------------
    def _persist(self) -> bool:
        return core.save_json_atomic(self.path, self.doc)

    def create(self, name: str, credential_hash: str, kind: str = "web",
               gateway_id: str = "", legacy_sids=None, created=None) -> dict:
        with self.lock:
            dev = {
                "id": uuid.uuid4().hex,
                "name": core.clamp_display_name(name, "手机"),
                "alias": "",
                "kind": kind,
                "created_at": float(created or time.time()),
                "last_seen": time.time(),
                "last_gateway": gateway_id,
                "credential_hash": credential_hash,
                "revoked": False,
                "legacy_sids": list(legacy_sids or []),
            }
            self.devices[dev["id"]] = dev
            self._persist()
            return dev

    def adopt(self, device_id: str, name: str, credential_hash: str, gen: int = 2) -> dict:
        """跨网关恢复迁移：保留原 device_id 落入本网关目录（原子写入）。"""
        with self.lock:
            dev = self.devices.get(device_id)
            if dev is None:
                dev = {"id": device_id, "name": core.clamp_display_name(name, "手机"),
                       "alias": "", "kind": "web", "created_at": time.time(),
                       "last_seen": time.time(), "last_gateway": "",
                       "credential_hash": credential_hash, "revoked": False,
                       "legacy_sids": [], "gen": gen}
                self.devices[device_id] = dev
            else:
                dev["credential_hash"] = credential_hash
                dev["revoked"] = False
                dev["gen"] = max(int(dev.get("gen", 1)), gen)
                dev["last_seen"] = time.time()
            self._persist()
            return dev

    def get(self, device_id: str) -> dict | None:
        with self.lock:
            return self.devices.get(device_id)

    def by_credential(self, token: str) -> dict | None:
        """长期凭证 → 设备。仅哈希比对；吊销/空凭证一律拒绝。"""
        if not token:
            return None
        digest = _sha256_text(token)
        with self.lock:
            for dev in self.devices.values():
                if dev.get("revoked"):
                    continue
                if secrets.compare_digest(digest, dev.get("credential_hash", "")):
                    return dev
        return None

    def touch(self, device_id: str, gateway_id: str | None = None):
        with self.lock:
            dev = self.devices.get(device_id)
            if dev is None:
                return
            now = time.time()
            dev["last_seen"] = now
            changed_gw = bool(gateway_id) and dev.get("last_gateway") != gateway_id
            if gateway_id:
                dev["last_gateway"] = gateway_id
            # V4.9.5：落盘节流 30s——前端 5s 轮询原先每请求都原子写设备目录
            if changed_gw or now - dev.get("_touch_persist", 0) > 30:
                dev["_touch_persist"] = now
                self._persist()

    def rotate_credential(self, device_id: str, new_hash: str) -> bool:
        """原子轮换凭证（跨网关恢复授权用）。多标签并发下以最后一次提交为准。"""
        with self.lock:
            dev = self.devices.get(device_id)
            if dev is None or dev.get("revoked"):
                return False
            dev["credential_hash"] = new_hash
            dev["last_seen"] = time.time()
            return self._persist()

    def rename(self, device_id: str, name: str) -> bool:
        with self.lock:
            dev = self.devices.get(device_id)
            if dev is None:
                return False
            dev["name"] = core.clamp_display_name(name, dev["name"])
            return self._persist()

    def revoke(self, device_id: str) -> bool:
        """吊销：凭证立即失效，设备行保留（历史归属不丢）。"""
        with self.lock:
            dev = self.devices.get(device_id)
            if dev is None:
                return False
            dev["revoked"] = True
            dev["credential_hash"] = ""
            return self._persist()

    def forget(self, device_id: str) -> bool:
        """忘记设备：删除身份行，必须重新授权；文件记录仍按 device_id 留存。"""
        with self.lock:
            if device_id not in self.devices:
                return False
            self.devices.pop(device_id, None)
            return self._persist()

    def snapshot(self) -> list:
        with self.lock:
            out = []
            for dev in self.devices.values():
                out.append({"id": dev["id"], "name": dev["name"],
                            "alias": dev.get("alias", ""), "kind": dev.get("kind", "web"),
                            "created": dev.get("created_at", 0),
                            "last_seen": dev.get("last_seen", 0),
                            "revoked": bool(dev.get("revoked")),
                            "last_gateway": dev.get("last_gateway", "")})
            return sorted(out, key=lambda x: -x["created"])

    # ---------------- 旧 sessions 迁移 ----------------
    def migrate_sessions(self, sessions: dict, sessions_path: Path) -> int:
        """可重入迁移：备份 → 逐条可验证旧凭证建立映射 → 原子提交。

        返回本次新映射条数。已带 device_id 且设备存在的会话跳过；
        凭证哈希已映射过的会话复用同一设备（重跑不重复建设备）。
        """
        sessions_path = Path(sessions_path)
        with self.lock:
            backup = sessions_path.parent / BACKUP_NAME
            if not backup.exists() and sessions:
                core.save_json_atomic(backup, sessions)
            migrated = 0
            for sid, sess in sessions.items():
                if not isinstance(sess, dict):
                    continue
                did = sess.get("device_id", "")
                if did and did in self.devices:
                    continue
                token_sha = sess.get("token_sha", "")
                if not token_sha:
                    continue
                dev = None
                for d in self.devices.values():
                    if d.get("credential_hash") == token_sha:
                        dev = d
                        break
                if dev is None:
                    dev = self.create(sess.get("name", "手机"), token_sha,
                                      legacy_sids=[sid],
                                      created=sess.get("created"))
                else:
                    legacy = dev.setdefault("legacy_sids", [])
                    if sid not in legacy:
                        legacy.append(sid)
                    self._persist()
                sess["device_id"] = dev["id"]
                migrated += 1
            if migrated:
                self._persist()
            return migrated


_REGISTRY: DeviceRegistry | None = None
_REG_LOCK = threading.Lock()


def get_registry() -> DeviceRegistry:
    global _REGISTRY
    with _REG_LOCK:
        if _REGISTRY is None:
            _REGISTRY = DeviceRegistry()
        return _REGISTRY
