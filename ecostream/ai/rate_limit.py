"""In-memory quota per org (per day) and per IP (per hour) for paid/free LLM calls.

Pha 1 runs a single instance, so process memory is enough. Only real network calls
consume quota; cache and demo-cache hits are free.
"""
from __future__ import annotations

import threading
import time
from collections import defaultdict
from dataclasses import dataclass


class AIQuotaExceeded(Exception):
    pass


@dataclass(frozen=True)
class QuotaContext:
    org_id: str = "public"
    ip: str = "unknown"


class RateLimiter:
    def __init__(self):
        self._lock = threading.Lock()
        self._org: dict[tuple[str, str], int] = defaultdict(int)
        self._ip: dict[tuple[str, int], int] = defaultdict(int)

    def reset(self) -> None:
        with self._lock:
            self._org.clear()
            self._ip.clear()

    def consume(self, ctx: QuotaContext, max_per_org_day: int, max_per_ip_hour: int) -> None:
        day = time.strftime("%Y-%m-%d", time.gmtime())
        hour = int(time.time() // 3600)
        with self._lock:
            org_key, ip_key = (ctx.org_id, day), (ctx.ip, hour)
            if max_per_org_day and self._org[org_key] >= max_per_org_day:
                raise AIQuotaExceeded("Doanh nghiệp đã dùng hết lượt AI hôm nay")
            if max_per_ip_hour and self._ip[ip_key] >= max_per_ip_hour:
                raise AIQuotaExceeded("Địa chỉ mạng này đã dùng hết lượt AI trong giờ")
            self._org[org_key] += 1
            self._ip[ip_key] += 1

    def remaining_today(self, org_id: str, max_per_org_day: int) -> int | None:
        if not max_per_org_day:
            return None
        day = time.strftime("%Y-%m-%d", time.gmtime())
        with self._lock:
            return max(0, max_per_org_day - self._org[(org_id, day)])


rate_limiter = RateLimiter()
