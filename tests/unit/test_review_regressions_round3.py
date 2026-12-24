"""Регрессионные тесты по замечаниям третьего ревью CodeRabbit."""

from __future__ import annotations

import asyncio
import threading
from typing import Any
from unittest.mock import MagicMock, patch

import pytest

from chutils.cache import BaseCacheBackend, InMemoryCacheBackend, cache_with_ttl
from chutils.exceptions import ChutilsTimeoutError
from chutils.http import AsyncHttpClient, HttpClient, HttpxAsyncTransport, HttpxSyncTransport
from chutils.http.orchestration import prepare_request
from chutils.http.resilience_runtime import ResilienceRuntime
from chutils.store.backends.memory import MemoryStore
from chutils.store.decorator import store_cache
from chutils.store.manager import StoreManager


# ─── HTTP: origin и заголовки ────────────────────────────────────────────────


def test_prepare_request_scopes_headers_by_origin() -> None:
    base_headers = {"Authorization": "Bearer secret", "X-A": "1"}

    same = prepare_request(
        "GET",
        "/p",
        base_url="https://api.example.com",
        default_headers=base_headers,
        headers={"x-a": "2"},
        json_data=None,
        data=None,
        timeout=None,
        default_timeout=None,
    )
    assert same.headers == {"Authorization": "Bearer secret", "x-a": "2"}

    normalized = prepare_request(
        "GET",
        "https://API.EXAMPLE.COM:443/p",
        base_url="https://api.example.com",
        default_headers=base_headers,
        headers=None,
        json_data=None,
        data=None,
        timeout=None,
        default_timeout=None,
    )
    assert normalized.headers == base_headers

    foreign = prepare_request(
        "GET",
        "https://other.example/p",
        base_url="https://api.example.com",
        default_headers=base_headers,
        headers={"X-Req": "1"},
        json_data=None,
        data=None,
        timeout=None,
        default_timeout=None,
    )
    assert foreign.headers == {"X-Req": "1"}

    no_base = prepare_request(
        "GET",
        "https://other.example/p",
        base_url="",
        default_headers=base_headers,
        headers=None,
        json_data=None,
        data=None,
        timeout=None,
        default_timeout=None,
    )
    assert no_base.headers == {}


def test_clients_do_not_send_default_headers_to_foreign_origin() -> None:
    httpx = pytest.importorskip("httpx")
    seen_sync: list[tuple[str, str | None]] = []

    def sync_handler(request: httpx.Request) -> httpx.Response:
        seen_sync.append((str(request.url), request.headers.get("authorization")))
        return httpx.Response(200)

    with HttpClient(
        base_url="https://api.example.com",
        default_headers={"Authorization": "Bearer secret"},
        transport=httpx.MockTransport(sync_handler),
    ) as client:
        client.get("/ok")
        client.get("https://evil.example/hook")

    assert seen_sync == [
        ("https://api.example.com/ok", "Bearer secret"),
        ("https://evil.example/hook", None),
    ]

    seen_async: list[tuple[str, str | None]] = []

    async def async_scenario() -> None:
        async def async_handler(request: httpx.Request) -> httpx.Response:
            seen_async.append((str(request.url), request.headers.get("authorization")))
            return httpx.Response(200)

        client = AsyncHttpClient(
            base_url="https://api.example.com",
            default_headers={"Authorization": "Bearer secret"},
            transport=httpx.MockTransport(async_handler),
        )
        try:
            await client.get("/ok")
            await client.get("https://evil.example/hook")
        finally:
            await client.aclose()

    asyncio.run(async_scenario())
    assert seen_async == [
        ("https://api.example.com/ok", "Bearer secret"),
        ("https://evil.example/hook", None),
    ]


def test_fallback_does_not_send_default_headers_to_foreign_origin() -> None:
    mock_resp = MagicMock(status=200, headers={}, read=MagicMock(return_value=b"ok"))
    mock_resp.__enter__ = lambda s: s
    mock_resp.__exit__ = MagicMock(return_value=False)

    with (
        patch("urllib.request.urlopen", return_value=mock_resp),
        patch("urllib.request.Request") as mock_req_cls,
    ):
        mock_req_cls.return_value = MagicMock()
        client = __import__(
            "chutils.http.fallback", fromlist=["UrllibFallbackClient"]
        ).UrllibFallbackClient(
            base_url="https://api.example.com",
            default_headers={"Authorization": "Bearer secret"},
        )
        client.get("https://evil.example/hook", headers={"X-Req": "1"})

    headers = mock_req_cls.call_args.kwargs.get("headers", {})
    assert headers == {"X-Req": "1"}


def test_transport_injected_client_origin_and_normalized_origin() -> None:
    httpx = pytest.importorskip("httpx")
    seen: list[tuple[str, str | None]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append((str(request.url), request.headers.get("authorization")))
        return httpx.Response(200)

    injected = httpx.Client(
        base_url="https://evil.example",
        transport=httpx.MockTransport(handler),
    )
    transport = HttpxSyncTransport(
        base_url="https://api.example.com",
        default_headers={"Authorization": "Bearer secret"},
    )
    transport.client = injected
    try:
        transport.request("GET", "/relative", headers={})
    finally:
        transport.close()

    assert seen == [("https://evil.example/relative", None)]

    seen.clear()
    injected_same = httpx.Client(
        base_url="https://api.example.com",
        transport=httpx.MockTransport(handler),
    )
    transport.client = injected_same
    try:
        transport.request("GET", "/relative", headers={})
        transport.request("GET", "https://API.EXAMPLE.COM:443/absolute", headers={})
    finally:
        transport.close()

    assert seen == [
        ("https://api.example.com/relative", "Bearer secret"),
        ("https://api.example.com/absolute", "Bearer secret"),
    ]


@pytest.mark.asyncio
async def test_async_transport_injected_client_origin() -> None:
    httpx = pytest.importorskip("httpx")
    seen: list[tuple[str, str | None]] = []

    async def handler(request: httpx.Request) -> httpx.Response:
        seen.append((str(request.url), request.headers.get("authorization")))
        return httpx.Response(200)

    injected = httpx.AsyncClient(
        base_url="https://evil.example",
        transport=httpx.MockTransport(handler),
    )
    transport = HttpxAsyncTransport(
        base_url="https://api.example.com",
        default_headers={"Authorization": "Bearer secret"},
    )
    transport.client = injected
    try:
        await transport.request("GET", "/relative", headers={})
    finally:
        await transport.aclose()

    assert seen == [("https://evil.example/relative", None)]


# ─── ResilienceRuntime: резервирование бюджета ───────────────────────────────


def test_runtime_reserves_budget_before_submit() -> None:
    runtime = ResilienceRuntime(timeout=5.0)
    runtime._abandoned_limit = 1
    started = threading.Event()
    release = threading.Event()
    calls = 0

    def hang() -> str:
        nonlocal calls
        calls += 1
        started.set()
        release.wait(timeout=2.0)
        return "done"

    worker = threading.Thread(target=lambda: runtime.run_sync(hang))
    worker.start()
    try:
        assert started.wait(timeout=1.0)
        assert runtime._abandoned == 1
        with pytest.raises(ChutilsTimeoutError):
            runtime.run_sync(lambda: "second")
        assert calls == 1
    finally:
        release.set()
        worker.join(timeout=2.0)
        for _ in range(100):
            if runtime._abandoned == 0:
                break
            threading.Event().wait(0.01)
        runtime.close()

    assert runtime._abandoned == 0
    assert calls == 1


# ─── Cache: согласованное наличие и инвалидация ──────────────────────────────


class _DefaultAwareBackend(BaseCacheBackend[Any]):
    def __init__(self) -> None:
        self._value: Any = object()
        self._present = False

    def get(self, key: str, default: Any = None) -> Any:
        return self._value if self._present else default

    def set(
        self,
        key: str,
        value: Any,
        ttl: float | None = None,
        tags: list[str] | None = None,
    ) -> bool:
        self._value = value
        self._present = True
        return True

    def delete(self, key: str) -> bool:
        existed = self._present
        self._present = False
        return existed

    def exists(self, key: str) -> bool:
        return self._present

    def clear(self) -> bool:
        self._present = False
        return True

    def invalidate_tag(self, tag: str) -> None:
        pass

    async def aget(self, key: str, default: Any = None) -> Any:
        return self.get(key, default)

    async def aexists(self, key: str) -> bool:
        return self.exists(key)


def test_base_backend_presence_consistent_with_stored_none() -> None:
    backend = _DefaultAwareBackend()
    assert backend.get_with_presence("k") == (False, None)
    assert asyncio.run(backend.aget_with_presence("k")) == (False, None)

    backend.set("k", None)
    assert backend.get_with_presence("k") == (True, None)
    assert asyncio.run(backend.aget_with_presence("k")) == (True, None)


def test_late_none_is_not_written_after_invalidation_sync() -> None:
    backend = InMemoryCacheBackend()
    started = threading.Event()
    release = threading.Event()
    calls = 0

    @cache_with_ttl(
        ttl=60,
        backend=backend,
        cache_none=True,
        key_builder=lambda args, kwargs: "same-key",
    )
    def compute() -> Any:
        nonlocal calls
        calls += 1
        if calls == 1:
            started.set()
            release.wait(timeout=2.0)
            return None
        return "fresh"

    worker = threading.Thread(target=compute)
    worker.start()
    try:
        assert started.wait(timeout=1.0)
        backend.set("same-key", "object")
        compute.invalidate()
    finally:
        release.set()
        worker.join(timeout=2.0)

    assert calls == 1
    assert backend.get_with_presence("same-key") == (False, None)
    assert compute() == "fresh"
    assert calls == 2


@pytest.mark.asyncio
async def test_late_none_is_not_written_after_invalidation_async() -> None:
    backend = InMemoryCacheBackend()
    started = asyncio.Event()
    release = asyncio.Event()
    calls = 0

    @cache_with_ttl(
        ttl=60,
        backend=backend,
        cache_none=True,
        key_builder=lambda args, kwargs: "same-key",
    )
    async def compute() -> Any:
        nonlocal calls
        calls += 1
        if calls == 1:
            started.set()
            await release.wait()
            return None
        return "fresh"

    task = asyncio.create_task(compute())
    try:
        await started.wait()
        backend.set("same-key", "object")
        await compute.ainvalidate()
        release.set()
        assert await task is None
    finally:
        release.set()

    assert calls == 1
    assert backend.get_with_presence("same-key") == (False, None)
    assert await compute() == "fresh"
    assert calls == 2


def test_store_cache_late_none_not_written_after_invalidate() -> None:
    manager = StoreManager(backend=MemoryStore())
    started = threading.Event()
    release = threading.Event()
    calls = 0

    @store_cache(store=manager, ttl=60)
    def compute() -> Any:
        nonlocal calls
        calls += 1
        if calls == 1:
            started.set()
            release.wait(timeout=2.0)
            return None
        return "fresh"

    worker = threading.Thread(target=compute)
    worker.start()
    try:
        assert started.wait(timeout=1.0)
        compute.invalidate()
    finally:
        release.set()
        worker.join(timeout=2.0)

    assert calls == 1
    assert compute() == "fresh"
    assert calls == 2
