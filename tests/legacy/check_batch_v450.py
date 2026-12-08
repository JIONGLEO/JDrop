import queue
import sys
import tempfile
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
import lan_drop as app

with tempfile.TemporaryDirectory() as directory:
    local = SimpleNamespace(
        cfg={"device_id": "origin"}, host_name="测试", event_queue=queue.Queue(),
        discovery=SimpleNamespace(resolve_target=lambda pid: {"ip": pid, "port": 8765}),
    )
    with patch.object(app, "MESSAGES_PATH", Path(directory) / "messages.json"):
        manager = app.MessageManager(local)
        manager._stop.set()
        tried = []
        def reply(ip, port, path, body, timeout):
            tried.append((ip, body["message_id"]))
            if ip == "B" and len(tried) < 3:
                return 503, {}
            return 200, {"ok": True}
        with patch.object(app, "http_post_json", reply):
            batch = manager.compose_out(["A", "B"], "测试群发")
            manager._flush_outbox()
            assert manager.store["batches"][batch]["state"] == {"A": "sent", "B": "failed"}
            manager._flush_outbox()
            assert [pid for pid, _ in tried] == ["A", "B"]
            assert manager.retry_batch(batch)
            manager._flush_outbox()
            assert tried[1] == tried[2]
            assert manager.store["batches"][batch]["state"] == {"A": "sent", "B": "sent"}
        with patch.object(manager, "_persist", return_value=False):
            try:
                manager.compose_out(["C"], "磁盘失败时的草稿")
            except OSError:
                pass
            else:
                raise AssertionError("write failure reported as success")
            assert "C" not in manager.store["conversations"]
print("PASS: partial retry only failed recipient, stable message ID, persist failure rollback")
