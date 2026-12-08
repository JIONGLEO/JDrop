import json
import sys
import socket
import threading
import time
from types import SimpleNamespace
import tempfile
from pathlib import Path
from unittest.mock import patch

base = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(base / "src"))
import lan_drop as app
import network_tools as net
import user_data

rows = [
    {"IP": "192.168.12.22", "Prefix": 24, "Alias": "Wi-Fi", "Index": 7},
    {"IP": "10.0.8.40", "Prefix": 21, "Alias": "Ethernet", "Index": 8},
    {"IP": "10.30.0.15", "Prefix": 24, "Alias": "VPN", "Index": 9},
    {"IP": "127.0.0.1", "Prefix": 8, "Alias": "Loopback"},
]
interfaces = net.broadcast_interfaces(rows)
assert [(item["IP"], item["Broadcast"]) for item in interfaces] == [
    ("192.168.12.22", "192.168.12.255"), ("10.0.8.40", "10.0.15.255")]
assert len(net.broadcast_interfaces(rows, True)) == 3
service = app.DiscoveryService("local", "测试", 8765)
with patch.object(app, "verify_peer_key", return_value=(True, "ok")) as verify:
    for address, device in (("192.168.12.22", "remote"), ("10.0.8.40", "remote"),
                            ("192.168.12.22", "different")):
        entry = service._peer_from_message({"id": device, "port": 8765, "name": device}, (address, 39876))
        service.peers[entry["key"]] = entry
    groups = {group["id"]: group for group in service.snapshot_groups()}
    assert groups["remote"]["endpoint_count"] == 2 and len(groups) == 2
    assert verify.call_args_list[0].args[0] == verify.call_args_list[1].args[0] == "remote"

with tempfile.TemporaryDirectory() as tmp:
    old, new = Path(tmp) / "old", Path(tmp) / "new"
    old.mkdir()
    documents = {"lan_drop_config.json": {"device_id": "original", "share_dir": r"E:\接收文件"},
                 "lan_drop_messages.json": {"conversations": {}},
                 "lan_drop_identity.json": {"secret_dpapi": "fixture"}}
    for name, doc in documents.items():
        (old / name).write_text(json.dumps(doc), encoding="utf-8")
    broken = old / "lan_drop_tasks.json"
    broken.write_text("{broken", encoding="utf-8")
    try:
        user_data.import_legacy(old, new)
        raise AssertionError("invalid input accepted")
    except ValueError:
        assert not user_data.has_data(new)
    broken.unlink()
    assert user_data.import_legacy(old, new) == len(documents)
    for name in documents:
        assert (old / name).read_bytes() == (new / name).read_bytes()
    try:
        user_data.import_legacy(old, new)
        raise AssertionError("overwrote destination")
    except ValueError:
        pass
print("PASS: directed broadcast math, endpoint/identity separation, migration and invalid-input protection")

# Use a temporary free loopback port, without disturbing running LAN Drop instances.
with tempfile.TemporaryDirectory() as tmp, socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as reserve:
    reserve.bind(("127.0.0.1", 0))
    port = reserve.getsockname()[1]
    reserve.close()
    local = app.DiscoveryService("test-local", "local", 8765)
    with (patch.object(app, "DISCOVERY_PORT", port),
          patch.object(app, "IDENTITY_PATH", Path(tmp) / "identity.json"),
          patch.object(app, "device_fingerprint", return_value="test-fp")):
        listener = threading.Thread(target=local._listen_loop, daemon=True)
        listener.start()
        deadline = time.monotonic() + 3
        while not local.listen_ready and time.monotonic() < deadline:
            time.sleep(.01)
        try:
            assert local.listen_ready, local.listen_error
            remote = {"type": "announce", "id": "test-remote", "port": 8766, "name": "remote"}
            with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as packet:
                packet.sendto(json.dumps(remote).encode(), ("127.0.0.1", port))
            while not local.snapshot_groups() and time.monotonic() < deadline:
                time.sleep(.01)
            assert local.snapshot_groups()[0]["id"] == "test-remote"
        finally:
            local.stop()
            listener.join(2)
    with patch.object(app, "HTTP_BASE_PORT", 0):
        server, _ = app.start_http_server(SimpleNamespace())
        try:
            assert server.server_address[0] == "0.0.0.0"
            with socket.create_connection(("127.0.0.1", server.server_address[1]), timeout=2):
                pass
        finally:
            server.shutdown()
            server.server_close()
print("PASS: real local UDP receives a remote-style announce, real TCP listener accepts loopback")
