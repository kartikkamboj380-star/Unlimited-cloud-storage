"""In-memory sliding-window rate limiter (per key + scope). No external deps."""
from __future__ import annotations

import time
from collections import defaultdict, deque

from fastapi import HTTPException, status


class RateLimiter:
    def __init__(self) -> None:
        self._hits: dict[tuple[str, str], deque[float]] = defaultdict(deque)

    def check(self, key: str, scope: str, limit_per_min: int) -> None:
        if limit_per_min <= 0:
            return
        now = time.monotonic()
        window_start = now - 60.0
        dq = self._hits[(key, scope)]
        while dq and dq[0] < window_start:
            dq.popleft()
        if len(dq) >= limit_per_min:
            retry = int(dq[0] + 60.0 - now) + 1
            raise HTTPException(
                status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                detail=f"Too many requests. Try again in {retry}s",
                headers={"Retry-After": str(retry)},
            )
        dq.append(now)

    def reset(self) -> None:
        self._hits.clear()
