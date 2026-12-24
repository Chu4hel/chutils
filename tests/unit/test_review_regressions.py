"""Регрессионные тесты по замечаниям CodeRabbit к PR #26."""

from __future__ import annotations

import asyncio
import threading
import time
from typing import Any

import pytest

from chutils.cache import InMemoryCacheBackend, cache_with_ttl
from chutils.decorators import timeout
from chutils.exceptions import ChutilsTimeoutError
from chutils.http import HttpClient, HttpResponse
from chutils.http.resilience import ResiliencePolicy
from chutils.http.resilience_runtime import ResilienceRuntime
from chutils.http.response import CaseInsensitiveHeaders
from chutils.store.backends.memory import MemoryStore
from chutils.store.decorator import store_cache
from chutils.store.manager import StoreManager


# ─── cache / store ───────────────────────────────────────────────────────────


def test_in_memory_cache_none_presence_sync() -> None:
    cache = InMemoryCacheBackend()
    cache.set("key", None, ttl=60)

    assert cache.exists("key") is True
    assert cache.get_with_presence("key") == (True, None)


@pytest.mark.asyncio
async def test_in_memory_cache_none_presence_async() -> None:
    cache = InMemoryCacheBackend()
    await cache.aset("key", None, ttl=60)

    assert await cache.aexists("key") is True
    assert await cache.aget_with_presence("key") == (True, None)


def test_cache_none_uses_single_presence_check() -> None:
    class CountingBackend(InMemoryCacheBackend[Any]):
        def __init__(self) -> None:
            super().__init__()
            self.exists_calls = 0
            self.presence_calls = 0

        def exists(self, key: str) -> bool:
            self.exists_calls += 1
            return super().exists(key)

        def get_with_presence(self, key: str) -> tuple[bool, Any]:
            self.presence_calls += 1
            return super().get_with_presence(key)

    backend = CountingBackend()
    calls = 0

    @cache_with_ttl(ttl=60, backend=backend, cache_none=True)
    def compute() -> None:
        nonlocal calls
        calls += 1
        return None

    assert compute() is None
    assert compute() is None
    assert calls == 1
    assert backend.presence_calls == 3
    assert backend.exists_calls == 0


def test_store_manager_presence_distinguishes_none_and_corrupt() -> None:
    backend = MemoryStore()
    manager = StoreManager(backend=backend)
    manager.set("none-key", None)
    backend.set("broken-key", "{not-json")

    assert manager.get_with_presence("none-key") == (True, None)
    assert manager.get_with_presence("broken-key") == (False, None)
    assert manager.get("broken-key", "fallback") == "fallback"


@pytest.mark.asyncio
async def test_store_manager_presence_async() -> None:
    backend = MemoryStore()
    manager = StoreManager(backend=backend)
    await manager.aset("none-key", None)
    backend.set("broken-key", "{not-json")

    assert await manager.aget_with_presence("none-key") == (True, None)
    assert await manager.aget_with_presence("broken-key") == (False, None)


def test_store_cache_recomputes_corrupt_entry() -> None:
    backend = MemoryStore()
    manager = StoreManager(backend=backend)
    calls = 0

    @store_cache(store=manager, ttl=60)
    def compute(x: int) -> str:
        nonlocal calls
        calls += 1
        return f"value-{x}"

    assert compute(1) == "value-1"
    key = next(iter(backend._store))
    backend.set(key, "{not-json")

    assert compute(1) == "value-1"
    assert calls == 2


@pytest.mark.asyncio
async def test_store_cache_async_recomputes_corrupt_entry() -> None:
    backend = MemoryStore()
    manager = StoreManager(backend=backend)
    calls = 0

    @store_cache(store=manager, ttl=60)
    async def compute(x: int) -> str:
        nonlocal calls
        calls += 1
        return f"value-{x}"

    assert await compute(1) == "value-1"
    key = next(iter(backend._store))
    await backend.aset(key, "{not-json")

    assert await compute(1) == "value-1"
    assert calls == 2


# ─── HTTP response / transport ───────────────────────────────────────────────


def test_http_response_accepts_plain_dict_and_popitem_lifo() -> None:
    response = HttpResponse(200, {"ETag": "v1"}, b"ok", 0.01, "http://example.com")
    assert response.headers["etag"] == "v1"

    headers = CaseInsensitiveHeaders({"A": "1", "B": "2"})
    headers["a"] = "3"
    assert headers.popitem() == ("a", "3")
    assert headers.popitem() == ("B", "2")


def test_httpx_transport_uses_current_default_headers() -> None:
    httpx = pytest.importorskip("httpx")
    seen: list[str | None] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request.headers.get("authorization"))
        return httpx.Response(200)

    client = HttpClient(
        base_url="https://example.com",
        default_headers={"Authorization": "Bearer old"},
        transport=httpx.MockTransport(handler),
    )
    with client:
        client.get("/first")
        client.default_headers.clear()
        client.get("/second")

    assert seen == ["Bearer old", None]


# ─── resilience / timeout ────────────────────────────────────────────────────


def test_apply_sync_semaphore_wait_counts_toward_timeout() -> None:
    policy = ResiliencePolicy(retries=0, timeout=0.2, max_concurrency=1)
    sem = policy._runtime.sync_semaphore
    assert sem is not None
    sem.acquire()
    releaser = threading.Timer(0.6, sem.release)
    releaser.start()
    try:
        start = time.monotonic()
        with pytest.raises(ChutilsTimeoutError):
            policy.apply_sync(lambda: "second")
        assert time.monotonic() - start < 0.45
    finally:
        releaser.join()


def test_runtime_orphan_budget_limits_hung_calls() -> None:
    runtime = ResilienceRuntime(timeout=0.05, max_concurrency=1)
    release = threading.Event()
    calls = 0

    def hang() -> str:
        nonlocal calls
        calls += 1
        release.wait(timeout=2.0)
        return "late"

    try:
        with pytest.raises(ChutilsTimeoutError):
            runtime.run_sync(hang)
        with pytest.raises(ChutilsTimeoutError):
            runtime.run_sync(hang)
        assert calls == 2

        third_calls = 0

        def third() -> str:
            nonlocal third_calls
            third_calls += 1
            return "third"

        with pytest.raises(ChutilsTimeoutError):
            runtime.run_sync(third)
        assert third_calls == 0

        release.set()
        for _ in range(100):
            if runtime._abandoned == 0:
                break
            time.sleep(0.01)
        assert runtime.run_sync(lambda: "ok") == "ok"
    finally:
        release.set()
        runtime.close()


def test_runtime_close_rejects_new_submissions() -> None:
    runtime = ResilienceRuntime(timeout=1.0)
    assert runtime.run_sync(lambda: 1) == 1
    runtime.close()

    with pytest.raises(RuntimeError):
        runtime.run_sync(lambda: 2)


def test_timeout_decorator_and_runtime_keep_user_timeout_error() -> None:
    @timeout(1.0)
    def sync_user_timeout() -> None:
        raise TimeoutError("user sync timeout")

    with pytest.raises(TimeoutError, match="user sync timeout"):
        sync_user_timeout()

    async def async_user_timeout() -> None:
        raise TimeoutError("user async timeout")

    @timeout(1.0)
    async def wrapped_async() -> None:
        await async_user_timeout()

    with pytest.raises(TimeoutError, match="user async timeout"):
        asyncio.run(wrapped_async())

    runtime = ResilienceRuntime(timeout=1.0)

    def runtime_user_timeout() -> None:
        raise TimeoutError("user runtime timeout")

    with pytest.raises(TimeoutError, match="user runtime timeout"):
        runtime.run_sync(runtime_user_timeout)
    runtime.close()
