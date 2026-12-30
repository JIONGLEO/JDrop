# -*- coding: utf-8 -*-
"""V5.3 / A-01 + T-01 + T-02 + T-10 + C-03 + C-05：统一传输控制面。

本模块是 Qt-free 的纯逻辑层，可被桌面直传、网关中继、手机上传与 HTTP 服务共用：

- TransferState / LEGAL_TRANSITIONS / TERMINAL_STATES：统一状态机与终态闸门；
- transition()：单一状态变更入口，非法迁移与终态回写一律拒绝；
- CancelToken：带代次的取消令牌，任何等待点均可在 0.5s 内中断；
- EventSequencer：单调序号 + 任务代次，UI 丢弃乱序/过期事件；
- ProgressWatchdog：无进展看门狗，僵死连接主动收口；
- RecallManager：撤回 发起→待确认(TTL)→同意/拒绝/过期/失败 + 回调发送方。
"""

from __future__ import annotations

import threading
import time
import uuid
from collections import defaultdict

# ---------------- 状态定义（T-01） ----------------

ST_QUEUED = "排队"
ST_PREFLIGHT = "预检"
ST_TRANSFERRING = "传输中"
ST_PAUSED = "已暂停"
ST_RECONNECT = "等待重连"
ST_VERIFY = "校验中"
ST_DONE = "已完成"
ST_CANCELLED = "已取消"
ST_REFUSED = "已拒绝"
ST_FAILED = "失败"
ST_RECALLED = "已撤回"
ST_STOPPED_RECV = "已停止接收"

TERMINAL_STATES = frozenset((ST_DONE, ST_CANCELLED, ST_REFUSED,
                             ST_FAILED, ST_RECALLED, ST_STOPPED_RECV))

LEGAL_TRANSITIONS = {
    ST_QUEUED: {ST_PREFLIGHT, ST_TRANSFERRING, ST_PAUSED, ST_CANCELLED, ST_FAILED, ST_REFUSED},
    ST_PREFLIGHT: {ST_TRANSFERRING, ST_PAUSED, ST_RECONNECT, ST_CANCELLED, ST_FAILED, ST_REFUSED},
    ST_TRANSFERRING: {ST_PAUSED, ST_RECONNECT, ST_VERIFY, ST_DONE,
                      ST_CANCELLED, ST_STOPPED_RECV, ST_FAILED, ST_REFUSED},
    ST_PAUSED: {ST_TRANSFERRING, ST_RECONNECT, ST_CANCELLED, ST_STOPPED_RECV, ST_FAILED},
    ST_RECONNECT: {ST_TRANSFERRING, ST_PAUSED, ST_CANCELLED, ST_STOPPED_RECV, ST_FAILED},
    ST_VERIFY: {ST_DONE, ST_CANCELLED, ST_FAILED, ST_STOPPED_RECV},
}
# 任何非终态都可因外部取消/故障进入终态（宽松兜底，防合法迁移表漏配）
FORCE_TERMINAL_FROM = frozenset(LEGAL_TRANSITIONS) | {"待发送", "等待同意", "等待接收", "发送中"}

RECALL_PENDING = "待确认"
RECALL_AGREED = "已同意"
RECALL_REFUSED = "已拒绝"
RECALL_EXPIRED = "已过期"
RECALL_FAILED = "失败"
RECALL_TERMINAL = frozenset((RECALL_AGREED, RECALL_REFUSED, RECALL_EXPIRED, RECALL_FAILED))


def is_terminal(status: str) -> bool:
    return status in TERMINAL_STATES


def can_transition(cur: str, nxt: str) -> bool:
    """终态闸门 + 合法迁移表。未知当前态允许进入任意态（兼容历史任务表）。"""
    if is_terminal(cur):
        return False
    if nxt in TERMINAL_STATES:
        return cur in FORCE_TERMINAL_FROM or cur not in LEGAL_TRANSITIONS
    allowed = LEGAL_TRANSITIONS.get(cur)
    return True if allowed is None else (nxt in allowed)


class StateRegistry:
    """进程内任务状态登记表（带代次 epoch），供 UI/服务端/发送端共享。"""

    def __init__(self):
        self._lock = threading.RLock()
        self._state: dict = {}
        self._epoch: dict = {}

    def epoch(self, task_id: str) -> int:
        with self._lock:
            return self._epoch.get(task_id, 0)

    def bump(self, task_id: str) -> int:
        with self._lock:
            e = self._epoch.get(task_id, 0) + 1
            self._epoch[task_id] = e
            return e

    def current(self, task_id: str) -> str:
        with self._lock:
            return self._state.get(task_id, "")

    def transition(self, task_id: str, to: str, reason: str = "",
                   epoch: int | None = None, task_store=None) -> bool:
        """返回是否实际发生迁移。终态回写与过期代次一律拒绝。"""
        with self._lock:
            cur = self._state.get(task_id, "")
            if epoch is not None and epoch != self._epoch.get(task_id, 0):
                return False
            # 任务表兜底：若内存中无记录而任务表已有终态，同样禁止回写
            if not cur and task_store is not None:
                try:
                    t = task_store.get(task_id)
                    if t:
                        cur = str(t.get("status") or "")
                        self._state[task_id] = cur
                except Exception:
                    pass
            if cur and not can_transition(cur, to):
                return False
            self._state[task_id] = to
        if task_store is not None:
            try:
                with task_store.lock:
                    t = task_store.tasks.get(task_id)
                    if t and not is_terminal(str(t.get("status") or "")):
                        t["status"] = to
                        t["updated"] = __import__("core.base", fromlist=["now_str"]).now_str()
                        if reason:
                            t["message"] = reason
                        task_store._persist()
                    elif t:
                        # 同步内存状态到已终态的任务表
                        self._state[task_id] = str(t.get("status"))
            except Exception:
                pass
        return True

    def mark_terminal(self, task_id: str, status: str, reason: str = "",
                      task_store=None) -> bool:
        return self.transition(task_id, status, reason, task_store=task_store)

    def clear(self, task_id: str):
        with self._lock:
            self._state.pop(task_id, None)
            self._epoch.pop(task_id, None)


REGISTRY = StateRegistry()


def transition(task_id: str, to: str, reason: str = "", epoch: int | None = None,
               task_store=None) -> bool:
    return REGISTRY.transition(task_id, to, reason, epoch=epoch, task_store=task_store)


# ---------------- CancelToken（C-03） ----------------

class CancelToken:
    """带代次的取消令牌：一次取消唤醒所有等待点，且可重复调用（幂等）。"""

    def __init__(self, task_id: str = "", epoch: int = 0):
        self.task_id = task_id
        self.epoch = epoch
        self._lock = threading.RLock()
        self._cancelled = False
        self._ev = threading.Event()
        self._reason = ""

    @property
    def cancelled(self) -> bool:
        with self._lock:
            return self._cancelled

    @property
    def reason(self) -> str:
        with self._lock:
            return self._reason

    def cancel(self, reason: str = "user_cancel"):
        with self._lock:
            if self._cancelled:
                return False
            self._cancelled = True
            self._reason = reason
            self._ev.set()
            return True

    def wait(self, timeout: float | None = None) -> bool:
        """等待取消；返回 True 表示已取消。"""
        return self._ev.wait(timeout=timeout) if timeout is not None else self._ev.wait()

    def raise_if_cancelled(self):
        if self.cancelled:
            raise CancelledError(self.reason or "user_cancel")

    def sleep(self, seconds: float) -> bool:
        """可被取消打断的睡眠；返回 False 表示被取消。"""
        return not self._ev.wait(timeout=max(0.0, seconds))


class CancelledError(Exception):
    """控制面取消异常，携带原因（user_cancel / receiver_stop / timeout）。"""

    def __init__(self, reason: str = "user_cancel"):
        super().__init__(reason)
        self.reason = reason


class CancelRegistry:
    def __init__(self):
        self._lock = threading.RLock()
        self._tokens: dict = {}

    def get(self, task_id: str, create: bool = True) -> CancelToken | None:
        with self._lock:
            tok = self._tokens.get(task_id)
            if tok is None and create:
                tok = CancelToken(task_id, REGISTRY.bump(task_id))
                self._tokens[task_id] = tok
            return tok

    def cancel(self, task_id: str, reason: str = "user_cancel") -> bool:
        tok = self.get(task_id, create=True)
        return tok.cancel(reason)

    def clear(self, task_id: str):
        with self._lock:
            self._tokens.pop(task_id, None)


CANCELS = CancelRegistry()


# ---------------- 事件幂等与顺序守护（T-10） ----------------

class EventSequencer:
    """为 (task_id, epoch) 分配单调序号，拒绝乱序与过期事件。"""

    def __init__(self):
        self._lock = threading.Lock()
        self._seq: dict = defaultdict(int)
        self._terminal: set = set()

    def next(self, task_id: str, epoch: int = 0) -> int:
        key = (task_id, epoch)
        with self._lock:
            self._seq[key] += 1
            return self._seq[key]

    def accept(self, task_id: str, seq: int, epoch: int = 0,
               terminal: bool = False) -> bool:
        key = (task_id, epoch)
        with self._lock:
            if task_id in self._terminal:
                return False            # 终态落定后忽略一切迟到事件
            if seq < self._seq[key]:
                return False            # 乱序
            self._seq[key] = seq
            if terminal:
                self._terminal.add(task_id)
            return True

    def reset(self, task_id: str):
        with self._lock:
            self._terminal.discard(task_id)
            for k in [k for k in self._seq if k[0] == task_id]:
                self._seq.pop(k, None)


EVENTS = EventSequencer()


# ---------------- 端到端传输看门狗（T-02） ----------------

class ProgressWatchdog:
    """单调时钟看门狗：无进展超过阈值即触发回调（关闭连接 + 受控续传）。"""

    def __init__(self, on_stall, base_timeout: float = 30.0):
        self._on_stall = on_stall
        self._base_timeout = base_timeout
        self._lock = threading.Lock()
        self._tasks: dict = {}
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._loop, name="jdrop-watchdog", daemon=True)

    def start(self):
        if not self._thread.is_alive():
            self._stop.clear()
            self._thread.start()

    def stop(self):
        self._stop.set()

    def watch(self, task_id: str, block_bytes: int = 4 * 1024 * 1024):
        with self._lock:
            self._tasks[task_id] = [time.monotonic(), block_bytes, 0]

    def progress(self, task_id: str, nbytes: int = 0):
        with self._lock:
            e = self._tasks.get(task_id)
            if e is not None:
                e[0] = time.monotonic()
                e[1] = max(1024, nbytes) if nbytes else e[1]
                e[2] += 1

    def unwatch(self, task_id: str):
        with self._lock:
            self._tasks.pop(task_id, None)

    def _loop(self):
        while not self._stop.wait(2.0):
            now = time.monotonic()
            due = []
            with self._lock:
                for tid, e in list(self._tasks.items()):
                    # max(30s, 4 × 实测块耗时)
                    est = min(60.0, (e[1] / max(1.0, 4 * 1024 * 1024)) * 4.0)
                    limit = max(self._base_timeout, est)
                    if now - e[0] > limit:
                        due.append(tid)
                        self._tasks.pop(tid, None)
            for tid in due:
                try:
                    self._on_stall(tid)
                except Exception:
                    pass


# ---------------- 撤回状态机（C-05） ----------------

class RecallRecord:
    def __init__(self, file_id: str, sender_id: str, name: str,
                 ttl: float = 300.0):
        self.file_id = file_id
        self.sender_id = sender_id
        self.name = name
        self.created = time.monotonic()
        self.ttl = ttl
        self.state = RECALL_PENDING
        self.confirmed_at: float = 0.0

    @property
    def expired(self) -> bool:
        return self.state == RECALL_PENDING and (time.monotonic() - self.created) > self.ttl

    @property
    def remaining(self) -> float:
        return max(0.0, self.ttl - (time.monotonic() - self.created))


class RecallManager:
    """撤回请求去重、TTL 过期与结果回调发送方。"""

    def __init__(self, ttl: float = 300.0, on_callback=None):
        self.ttl = ttl
        self._on_callback = on_callback
        self._lock = threading.RLock()
        self._pending: dict = {}         # (file_id, sender_id) -> RecallRecord
        self._history: dict = {}         # (file_id, sender_id) -> state

    def set_callback(self, fn):
        self._on_callback = fn

    def start(self, file_id: str, sender_id: str, name: str = "") -> tuple[bool, str]:
        """发起撤回；返回 (是否新建, 当前状态)。同键重复请求幂等。"""
        key = (str(file_id), str(sender_id))
        with self._lock:
            self._sweep_locked()
            if key in self._pending:
                return False, RECALL_PENDING
            if self._history.get(key) in RECALL_TERMINAL:
                return False, self._history[key]
            self._pending[key] = RecallRecord(key[0], key[1], name, self.ttl)
            return True, RECALL_PENDING

    def confirm(self, file_id: str, sender_id: str, accepted: bool) -> str:
        state = RECALL_AGREED if accepted else RECALL_REFUSED
        return self._finish(file_id, sender_id, state)

    def expire(self, file_id: str, sender_id: str) -> str:
        return self._finish(file_id, sender_id, RECALL_EXPIRED)

    def cancel_request(self, file_id: str, sender_id: str) -> str:
        """发送方撤销待确认的撤回请求。"""
        return self._finish(file_id, sender_id, RECALL_FAILED)

    def _finish(self, file_id: str, sender_id: str, state: str) -> str:
        key = (str(file_id), str(sender_id))
        cb = None
        with self._lock:
            self._sweep_locked()
            rec = self._pending.pop(key, None)
            if rec is None:
                return self._history.get(key, RECALL_FAILED)
            rec.state = state
            rec.confirmed_at = time.monotonic()
            self._history[key] = state
            cb = self._on_callback
        if cb is not None:
            try:
                cb({"file_id": file_id, "sender_id": sender_id,
                    "name": rec.name, "state": state})
            except Exception:
                pass
        return state

    def state_of(self, file_id: str, sender_id: str) -> str:
        key = (str(file_id), str(sender_id))
        with self._lock:
            self._sweep_locked()
            if key in self._pending:
                return RECALL_PENDING
            return self._history.get(key, "")

    def pending_info(self, file_id: str, sender_id: str) -> dict | None:
        key = (str(file_id), str(sender_id))
        with self._lock:
            self._sweep_locked()
            r = self._pending.get(key)
            return {"file_id": r.file_id, "sender_id": r.sender_id,
                    "name": r.name, "state": r.state,
                    "remaining": round(r.remaining, 1)} if r else None

    def sweep(self) -> list[dict]:
        expired = []
        with self._lock:
            self._sweep_locked(expired)
        for e in expired:
            cb = self._on_callback
            if cb:
                try:
                    cb(e)
                except Exception:
                    pass
        return expired

    def _sweep_locked(self, out: list | None = None):
        now = time.monotonic()
        for key, rec in list(self._pending.items()):
            if rec.expired:
                self._pending.pop(key, None)
                rec.state = RECALL_EXPIRED
                self._history[key] = RECALL_EXPIRED
                if out is not None:
                    out.append({"file_id": rec.file_id, "sender_id": rec.sender_id,
                                "name": rec.name, "state": RECALL_EXPIRED})


RECALLS = RecallManager(ttl=300.0)

__all__ = [k for k in list(globals()) if not k.startswith("__")]
