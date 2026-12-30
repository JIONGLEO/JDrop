# -*- coding: utf-8 -*-
"""V5.3 / C-06~C-10：桌面端取消/停止/撤回的统一控制面动作。

集中处理二次确认策略、对端取消通知、状态终态落定与 Toast，
避免首页与记录页各写各的导致行为不一致。
"""

from __future__ import annotations

from qt_dialogs import confirm

CONFIRM_PERCENT = 50
CONFIRM_SIZE = 100 * 1024 * 1024


def need_confirm(done: float, total: float) -> bool:
    """C-08：进度 > 50% 或文件 > 100MiB 时二次确认。"""
    try:
        if float(total) > CONFIRM_SIZE:
            return True
        if float(total) > 0 and float(done) * 100.0 / float(total) > CONFIRM_PERCENT:
            return True
    except Exception:
        pass
    return False


def stop_send(win, task_id: str, done: float = 0, total: float = 0):
    """发送端取消：通知对端 + 本地终态收口。"""
    eng = getattr(win.be, "engine", None)
    if eng is None:
        return False
    if need_confirm(done, total):
        ok = confirm(win, "停止发送",
                     "传输已过半或文件较大，中断后可从断点续传。确定停止发送吗？",
                     "停止发送", "继续传输", getattr(win, "theme_name", "light"))
        if not ok:
            return False
    eng.request_cancel(task_id)
    try:
        win.be.tasks.update(task_id, status="已取消", message="已取消")
    except Exception:
        pass
    win.toast("已停止发送，并已通知对方释放临时文件")
    return True


def stop_receive(win, task: dict, done: float = 0, total: float = 0):
    """C-06：接收端停止接收，走 /api/transfer/cancel(receiver_stop)。"""
    if need_confirm(done, total):
        ok = confirm(win, "停止接收",
                     "传输已过半或文件较大，中断后保留断点供对方续传。确定停止接收吗？",
                     "停止接收", "继续接收", getattr(win, "theme_name", "light"))
        if not ok:
            return False
    tid = str(task.get("task_id") or "")
    files = task.get("files") or []
    fid = str(files[0].get("file_id", "")) if files else ""
    # incoming_views 的 task_id 形如 "recv:<file_id>"，对端真实 task_id 在 task["task_id"]
    peer_ip = str(task.get("peer_ip") or task.get("target_ip") or "")
    peer_port = int(task.get("peer_port") or task.get("target_port") or 0)
    eng = getattr(win.be, "engine", None)
    if eng is not None:
        eng.request_stop_receive(tid, peer_ip, peer_port, fid)
    try:
        from core.state_machine import CANCELS, ST_STOPPED_RECV
        CANCELS.cancel(tid or fid, "receiver_stop")
    except Exception:
        pass
    win.toast("已停止接收，断点已保留，对方可续传")
    return True


def recall_pending(win, record: dict):
    """C-09：撤销待确认的撤回请求。"""
    import lan_core as core
    core.cancel_recall_request(record, win.be.cfg["device_id"])
    win.toast("已撤销撤回请求")

__all__ = [k for k in list(globals()) if not k.startswith("__")]
