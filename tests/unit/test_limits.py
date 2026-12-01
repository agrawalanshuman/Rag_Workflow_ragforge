from collections import OrderedDict
from concurrent.futures import ThreadPoolExecutor
from uuid import uuid4

import pytest
from fastapi import HTTPException

from ragforge.core import limits


def test_refill_and_evict_idle_buckets(monkeypatch: pytest.MonkeyPatch) -> None:
    now = 0.0
    monkeypatch.setattr(limits, "_buckets", OrderedDict())
    monkeypatch.setattr(limits, "monotonic", lambda: now)
    first, second = uuid4(), uuid4()
    limits.enforce_limit(first, "queries", 2)
    limits.enforce_limit(first, "queries", 2)
    now = 5.5
    with pytest.raises(HTTPException) as exc:
        limits.enforce_limit(first, "queries", 2)
    assert exc.value.status_code == 429
    assert exc.value.headers == {"Retry-After": "25"}
    now = 30.001
    limits.enforce_limit(first, "queries", 2)
    limits.enforce_limit(second, "queries", 2)
    limits.enforce_limit(first, "uploads", 1)
    now = 91.0
    limits.enforce_limit(second, "uploads", 1)
    assert list(limits._buckets) == [(second, "uploads")]


def test_concurrent_bucket_debits() -> None:
    tenant = uuid4()

    def request(_: int) -> int:
        try:
            limits.enforce_limit(tenant, "uploads", 3)
        except HTTPException as exc:
            return exc.status_code
        return 200

    with ThreadPoolExecutor(max_workers=8) as executor:
        codes = list(executor.map(request, range(12)))
    assert codes.count(200) == 3
    assert codes.count(429) == 9
