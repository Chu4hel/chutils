"""Регрессионные тесты по замечаниям второго ревью CodeRabbit."""

from __future__ import annotations

import asyncio
import threading
from typing import Any

import pytest

from chutils.cache import BaseCacheBackend, InMemoryCacheBackend, cache_with_ttl
from chutils.exceptions import ChutilsTimeoutError
from chutils.http import HttpxSyncTransport
from chutils.http.resilience import ResiliencePolicy
from chutils.http.resilience_runtime import ResilienceRuntime
from chutils.store.backends.memory import MemoryStore
from chutils.store.manager import StoreManager


class _AsyncPresenceBackend(BaseCacheBackend[str]):
    """Бэкенд с переопределённым асинхронным чтением и запрещённым sync-путём."""

    def get(self, key: str, default: str | None = None) -> str | None:
        raise AssertionError("синхронный get не должен вызываться")

    def exists(self, key: str) -> bool:
        raise AssertionError("синхронный exists не должен вызываться")

    def set(self, key: str, value: str, ttl: float | None = None, tags: list[str] | None = None) -> bool:
        return True

    def delete(self, key: str) -> bool:
        return True

    def clear(self) -> bool:
        return True

    def invalidate_tag(self, tag: str) -> None:
        pass

    async def aget(self, key: str, default: str | None = None) -> str | None:
        return "async-value"

    async def aexists(self, key: str) -> bool:
        return True


def test_base_backend_async_presence_uses_async_getters() -> None:
    backend = _AsyncPresenceBackend()
    assert asyncio.run(backend.aget_with_presence("k")) == (True, "async-value")


def test_policy_does_not_retry_user_timeout_error() -> None:
    policy = ResiliencePolicy(retries=3, retry_delay=0.0)
    calls = 0

    def func() -> str:
        nonlocal calls
        calls += 1
        raise TimeoutError("user timeout")

    with pytest.raises(TimeoutError, match="user timeout"):
        policy.apply_sync(func)
    assert calls == 1


def test_transport_headers_origin_and_case_insensitive_merge() -> None:
    httpx = pytest.importorskip("httpx")
    seen: list[tuple[str | None, list[str]]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(
            (
                request.headers.get("authorization"),
                request.headers.get_list("x-a"),
            )
        )
        return httpx.Response(200)

    transport = HttpxSyncTransport(
        base_url="https://example.com",
        default_headers={"Authorization": "Bearer secret", "X-A": "1"},
        httpx_transport=httpx.MockTransport(handler),
    )
    transport.request("GET", "/p", headers={"x-a": "2"})
    transport.request("GET", "https://other.example/p", headers={})

    assert seen == [("Bearer secret", ["2"]), (None, [])]


@pytest.mark.asyncio
async def test_raw_serializer_stored_none_is_present() -> None:
    manager = StoreManager(backend=MemoryStore(), serializer="raw")
    manager.set("none-key", None)

    assert manager.get_with_presence("none-key") == (True, None)
    assert manager.get_with_presence("missing") == (False, None)
    assert manager.get("none-key", "fallback") is None


def test_cache_none_sliding_does_not_rewrite_none() -> None:
    class CountingSetBackend(InMemoryCacheBackend[Any]):
        def __init__(self) -> None:
            super().__init__()
            self.set_calls = 0

        def set(
            self,
            key: str,
            value: Any,
            ttl: float | None = None,
            tags: list[str] | None = None,
        ) -> bool:
            self.set_calls += 1
            return super().set(key, value, ttl, tags)

    backend = CountingSetBackend()

    @cache_with_ttl(ttl=60, backend=backend, cache_none=True)
    def compute() -> None:
        return None

    assert compute() is None
    assert compute() is None
    assert backend.set_calls == 1


def test_runtime_removes_discarded_executor_from_registry() -> None:
    runtime = ResilienceRuntime(timeout=0.05, max_concurrency=1)
    release = threading.Event()

    def hang() -> str:
        release.wait(timeout=2.0)
        return "late"

    try:
        with pytest.raises(ChutilsTimeoutError):
            runtime.run_sync(hang)
        assert len(runtime._all_executors) == 0
    finally:
        release.set()
        runtime.close()
