# -*- coding: utf-8 -*-
"""
time_service.py — JDrop（原局域网传输助手）V4.7.2 统一时间服务

依据开发规范第 13 章与 docs/模块接口契约.md 第 3 节实现：
- 使用 ``datetime.now().astimezone()`` 语义的本地时间；禁止固定 UTC+8 或按 IP 推断。
- 五段问候语（边界按分钟）：凌晨好 / 早上好 / 中午好 / 下午好 / 晚上好。
- 自然日 day_key（YYYY-MM-DD）；超时与重试使用单调时钟。
- 后台每 30 秒巡检一次，仅在问候语变化时回调监听者。
- 时钟可注入，便于测试；内部时间一律带时区。

版本：V4.2.1
署名：小囧同学
"""

from __future__ import annotations

import threading
import time as _time
from datetime import datetime, timezone, timedelta
from typing import Callable, Optional

# 巡检间隔（秒）。规范要求 30 秒；测试可通过实例属性覆盖。
POLL_INTERVAL_SECONDS = 30.0

# 问候语分段：(起始小时, 结束小时含) —— 边界按分钟
# 00:00–05:59 凌晨好；06:00–10:59 早上好；11:00–12:59 中午好；
# 13:00–17:59 下午好；18:00–23:59 晚上好。
_GREETING_SEGMENTS: tuple[tuple[int, int, str], ...] = (
    (0, 5, "凌晨好"),
    (6, 10, "早上好"),
    (11, 12, "中午好"),
    (13, 17, "下午好"),
    (18, 23, "晚上好"),
)


def _greeting_for_hm(hour: int, minute: int) -> str:
    """按本地小时/分钟返回问候语；minute 仅用于边界防御，分段以整点分钟为准。"""
    for start, end, label in _GREETING_SEGMENTS:
        if start <= hour <= end:
            return label
    return "晚上好"  # 防御性回退，理论上不可达


class TimeService:
    """
    统一时间服务。

    :param clock: 可注入测试时钟，返回带时区或朴素 datetime；缺省使用系统本地时间。
    :param monotonic_clock: 可注入单调时钟，返回浮点秒；缺省使用 ``time.monotonic``。
    """

    def __init__(
        self,
        clock: Optional[Callable[[], datetime]] = None,
        monotonic_clock: Optional[Callable[[], float]] = None,
    ) -> None:
        self._clock = clock
        self._monotonic_clock = monotonic_clock or _time.monotonic
        self._listeners: list[Callable[[str], None]] = []
        self._lock = threading.RLock()
        self._stop_event = threading.Event()
        self._thread: Optional[threading.Thread] = None
        self._last_greeting: Optional[str] = None
        self.poll_interval: float = POLL_INTERVAL_SECONDS

    # ------------------------------------------------------------------
    # 时间取值
    # ------------------------------------------------------------------

    def now(self) -> datetime:
        """带时区的本地时间（``datetime.now().astimezone()`` 语义）。"""
        if self._clock is not None:
            dt = self._clock()
            if dt.tzinfo is None:
                # 朴素时间按系统本地时区补齐，不固定 UTC+8
                dt = dt.replace(tzinfo=datetime.now().astimezone().tzinfo)
            return dt
        return datetime.now().astimezone()

    def utcnow(self) -> datetime:
        """带时区 UTC 时间，供内部事件时间存储。"""
        return self.now().astimezone(timezone.utc)

    def day_key(self, dt: Optional[datetime] = None) -> str:
        """本地自然日键 ``YYYY-MM-DD``。"""
        target = dt if dt is not None else self.now()
        return target.astimezone().strftime("%Y-%m-%d")

    def greeting(self, dt: Optional[datetime] = None) -> str:
        """按本地时间返回五段问候语之一。"""
        target = (dt if dt is not None else self.now()).astimezone()
        return _greeting_for_hm(target.hour, target.minute)

    def monotonic(self) -> float:
        """单调时钟秒值，供超时/重试使用；不受系统时钟回拨影响。"""
        return float(self._monotonic_clock())

    # ------------------------------------------------------------------
    # 格式化
    # ------------------------------------------------------------------

    def format_hm(self, dt: Optional[datetime] = None) -> str:
        """24 小时制 ``HH:MM``。"""
        target = (dt if dt is not None else self.now()).astimezone()
        return target.strftime("%H:%M")

    def format_local(self, dt: Optional[datetime] = None) -> str:
        """完整本地时间字符串 ``YYYY-MM-DD HH:MM:SS``。"""
        target = (dt if dt is not None else self.now()).astimezone()
        return target.strftime("%Y-%m-%d %H:%M:%S")

    # ------------------------------------------------------------------
    # 问候语巡检与监听
    # ------------------------------------------------------------------

    def add_greeting_listener(self, callback: Callable[[str], None]) -> None:
        """注册问候语变化回调，参数为新问候语。"""
        with self._lock:
            if callback not in self._listeners:
                self._listeners.append(callback)

    def _check_greeting(self) -> Optional[str]:
        """巡检一次；问候语相对上次发生变化时通知监听者，返回新问候语。"""
        current = self.greeting()
        with self._lock:
            if self._last_greeting is None:
                self._last_greeting = current
                return None
            if current != self._last_greeting:
                self._last_greeting = current
                listeners = list(self._listeners)
            else:
                listeners = []
        for cb in listeners:
            try:
                cb(current)
            except Exception:
                # 监听者异常不影响后台巡检
                continue
        return current

    def start(self) -> None:
        """启动后台巡检线程（守护线程）；重复调用不重复起线程。"""
        if self._thread is not None and self._thread.is_alive():
            return
        self._stop_event.clear()
        # 先校准一次当前问候语，避免启动瞬间回调
        self._last_greeting = self.greeting()

        def _loop() -> None:
            while not self._stop_event.is_set():
                self._check_greeting()
                self._stop_event.wait(self.poll_interval)

        self._thread = threading.Thread(
            target=_loop, name="LANDrop-TimeService", daemon=True
        )
        self._thread.start()

    def stop(self) -> None:
        """停止后台巡检线程并等待退出。"""
        self._stop_event.set()
        if self._thread is not None:
            self._thread.join(timeout=2.0)
            self._thread = None
