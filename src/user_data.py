"""Separate per-user state and safely import one pre-installation data set."""
import json
import os
import shutil
import sys
import tempfile
from pathlib import Path

FILES = (
    "lan_drop_config.json", "lan_drop_identity.json", "lan_drop_messages.json",
    "lan_drop_tasks.json", "lan_drop_requests.json", "lan_drop_grants.json",
    "lan_drop_quota.json", "lan_drop_recall_pending.json", "lan_drop_webshare.json",
    "received_records.json", "sent_records.json",
    # V4.9.5：V4.8.x/V4.9 新增数据文件纳入迁移——旧清单遗漏导致
    # 已配对手机设备、网关信任、暂存路由在迁移后全部丢失
    "lan_drop_devices.json", "lan_drop_gw_trust.json",
    "lan_drop_mobile_sessions.json", "lan_drop_transfers.json",
)


def data_dir():
    # V4.14：开发/测试隔离开关——设置 JDROP_DATA_DIR 后全部数据读写落到该目录。
    # 背景：UI 截图工装若只改模块常量（lan_core.MESSAGES_PATH 等）无法覆盖
    # core/constants.py 在导入期已绑定的路径，曾把演示数据写进真实用户数据。
    override = os.environ.get("JDROP_DATA_DIR")
    if override:
        return Path(override)
    if sys.platform == "darwin":
        return Path.home() / "Library" / "Application Support" / "XiaoJiong" / "LANDrop"
    home = Path(os.environ.get("LOCALAPPDATA") or (Path.home() / "AppData" / "Local"))
    return home / "XiaoJiong" / "LANDrop"


def has_data(directory):
    return any((directory / name).exists() for name in FILES)


def import_legacy(source, destination):
    source, destination = Path(source).resolve(), Path(destination).resolve()
    if source == destination or has_data(destination):
        raise ValueError("目标已有数据，已停止导入")
    if not has_data(source):
        return 0
    destination.mkdir(parents=True, exist_ok=True)
    committed = []
    with tempfile.TemporaryDirectory(prefix=".import-", dir=destination) as stage:
        staged = []
        for name in FILES:
            original = source / name
            if not original.is_file():
                continue
            raw = original.read_bytes()
            document = json.loads(raw.decode("utf-8-sig"))
            if not isinstance(document, (dict, list)) or (
                    name == "lan_drop_config.json" and not isinstance(document, dict)):
                raise ValueError(f"无法导入 {name}：JSON 根类型无效")
            copy = Path(stage) / name
            # Normalize BOM only; application readers use utf-8.
            copy.write_bytes(raw.removeprefix(b"\xef\xbb\xbf"))
            staged.append(copy)
        try:
            for copy in staged:
                target = destination / copy.name
                # Exclusive creation also protects an existing file created by another process.
                with target.open("xb") as out:
                    committed.append(target)
                    with copy.open("rb") as source_file:
                        shutil.copyfileobj(source_file, out)
                    out.flush()
                    os.fsync(out.fileno())
                if target.read_bytes() != copy.read_bytes():
                    raise OSError(f"{copy.name} 写入校验失败")
        except BaseException:
            for target in reversed(committed):
                target.unlink(missing_ok=True)
            raise
    return len(committed)
