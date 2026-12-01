"""Process-local, per-tenant token buckets. Each bucket refills in one minute."""

from collections import OrderedDict
from math import ceil
from threading import Lock
from time import monotonic
from typing import Literal
from uuid import UUID

from fastapi import HTTPException

type Operation = Literal["uploads", "queries"]
_buckets: OrderedDict[tuple[UUID, Operation], tuple[float, float]] = OrderedDict()
_lock = Lock()


def enforce_limit(tenant: UUID, operation: Operation, capacity: int) -> None:
    key = (tenant, operation)
    with _lock:
        now = monotonic()
        # Retire fully refilled idle buckets with bounded work per request.
        for _ in range(16):
            if not _buckets or now - next(iter(_buckets.values()))[0] < 60:
                break
            _buckets.popitem(last=False)
        previous, tokens = _buckets.pop(key, (now, float(capacity)))
        tokens = min(capacity, tokens + (now - previous) * capacity / 60)
        if tokens < 1:
            _buckets[key] = (now, tokens)
            wait = ceil((1 - tokens) * 60 / capacity)
            raise HTTPException(
                429, f"Rate limit exceeded for {operation}", headers={"Retry-After": str(wait)}
            )
        _buckets[key] = (now, tokens - 1)
