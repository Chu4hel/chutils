"""Регрессионные тесты по замечаниям третьего ревью CodeRabbit."""

from __future__ import annotations

import asyncio
import threading
import time
import urllib.request
from typing import Any
from unittest.mock import MagicMock, patch

import pytest

from chutils.cache import BaseCacheBackend, InMemoryCacheBackend, cache_with_ttl
from chutils.exceptions import ChutilsTimeoutError
from chutils.http import AsyncHttpClient, HttpClient, HttpxAsyncTransport, HttpxSyncTransport
from chutils.http.orchestration import prepare_request
from chutils.http.resilience_runtime import ResilienceRuntime
from chutils.http.urllib_transport import _OriginSafeRedirectHandler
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
        patch("chutils.http.urllib_transport._open_url", return_value=mock_resp),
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


def test_runtime_waits_for_healthy_active_slot() -> None:
    runtime = ResilienceRuntime(timeout=1.0)
    runtime._abandoned_limit = 1
    started = threading.Event()
    release = threading.Event()
    results: list[object] = []
    errors: list[BaseException] = []

    def first() -> str:
        started.set()
        release.wait(timeout=2.0)
        return "first"

    def run_first() -> None:
        try:
            results.append(runtime.run_sync(first))
        except BaseException as exc:  # pragma: no cover - диагностика
            errors.append(exc)

    worker = threading.Thread(target=run_first)
    worker.start()
    try:
        assert started.wait(timeout=1.0)
        assert runtime._active == 1
        timer = threading.Timer(0.1, release.set)
        timer.start()
        try:
            assert runtime.run_sync(lambda: "second") == "second"
        finally:
            timer.join()
        worker.join(timeout=2.0)
        assert results == ["first"]
        assert errors == []
    finally:
        release.set()
        worker.join(timeout=2.0)
        runtime.close()

    for _ in range(100):
        if runtime._active == 0 and runtime._abandoned == 0:
            break
        time.sleep(0.01)
    assert runtime._active == 0
    assert runtime._abandoned == 0


def test_runtime_wait_respects_deadline_when_active_slot_busy() -> None:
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
        second_calls = 0

        def second() -> str:
            nonlocal second_calls
            second_calls += 1
            return "second"

        begin = time.monotonic()
        with pytest.raises(ChutilsTimeoutError):
            runtime.run_sync(second, timeout=0.05)
        assert time.monotonic() - begin >= 0.04
        assert second_calls == 0
    finally:
        release.set()
        worker.join(timeout=2.0)
        runtime.close()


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


# ─── Round 4: redirect, leading-space origin, cache races, clear ─────────────


def test_transport_redirect_preserves_same_origin_and_strips_foreign_defaults() -> None:
    httpx = pytest.importorskip("httpx")
    seen: list[tuple[str, str | None, str | None]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(
            (
                str(request.url),
                request.headers.get("x-api-key"),
                request.headers.get("authorization"),
            )
        )
        if request.url.path == "/start":
            return httpx.Response(302, headers={"Location": "/final"})
        if request.url.path == "/final" and request.url.host == "api.example.com":
            return httpx.Response(
                302, headers={"Location": "https://evil.example/next"}
            )
        return httpx.Response(200)

    injected = httpx.Client(
        base_url="https://api.example.com",
        follow_redirects=True,
        transport=httpx.MockTransport(handler),
    )
    transport = HttpxSyncTransport(
        base_url="https://api.example.com",
        default_headers={
            "X-API-Key": "secret",
            "Authorization": "Bearer token",
        },
    )
    transport.client = injected
    try:
        response = transport.request("GET", "/start", headers={})
    finally:
        transport.close()

    assert response.status_code == 200
    assert seen == [
        ("https://api.example.com/start", "secret", "Bearer token"),
        ("https://api.example.com/final", "secret", "Bearer token"),
        ("https://evil.example/next", None, None),
    ]


@pytest.mark.asyncio
async def test_async_transport_redirect_preserves_same_origin_and_strips_foreign_defaults() -> None:
    httpx = pytest.importorskip("httpx")
    seen: list[tuple[str, str | None, str | None]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(
            (
                str(request.url),
                request.headers.get("x-api-key"),
                request.headers.get("authorization"),
            )
        )
        if request.url.path == "/start":
            return httpx.Response(302, headers={"Location": "/final"})
        if request.url.path == "/final" and request.url.host == "api.example.com":
            return httpx.Response(
                302, headers={"Location": "https://evil.example/next"}
            )
        return httpx.Response(200)

    injected = httpx.AsyncClient(
        base_url="https://api.example.com",
        follow_redirects=True,
        transport=httpx.MockTransport(handler),
    )
    transport = HttpxAsyncTransport(
        base_url="https://api.example.com",
        default_headers={
            "X-API-Key": "secret",
            "Authorization": "Bearer token",
        },
    )
    transport.client = injected
    try:
        response = await transport.request("GET", "/start", headers={})
    finally:
        await transport.aclose()

    assert response.status_code == 200
    assert seen == [
        ("https://api.example.com/start", "secret", "Bearer token"),
        ("https://api.example.com/final", "secret", "Bearer token"),
        ("https://evil.example/next", None, None),
    ]


def test_transport_leading_space_url_not_treated_as_trusted() -> None:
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
        transport.request("GET", " https://API.EXAMPLE.COM/absolute", headers={})
    finally:
        transport.close()

    assert len(seen) == 1
    assert seen[0][0].startswith("https://evil.example/")
    assert seen[0][1] is None


@pytest.mark.asyncio
async def test_async_transport_leading_space_url_not_treated_as_trusted() -> None:
    httpx = pytest.importorskip("httpx")
    seen: list[tuple[str, str | None]] = []

    def handler(request: httpx.Request) -> httpx.Response:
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
        await transport.request("GET", " https://API.EXAMPLE.COM/absolute", headers={})
    finally:
        await transport.aclose()

    assert len(seen) == 1
    assert seen[0][0].startswith("https://evil.example/")
    assert seen[0][1] is None


def test_urllib_transport_redirect_handles_headers_by_origin() -> None:
    handler = _OriginSafeRedirectHandler()
    req = urllib.request.Request(
        "https://api.example.com/resource",
        headers={"Authorization": "Bearer secret", "X-API-Key": "k"},
        method="GET",
    )

    same = handler.redirect_request(
        req,
        None,
        301,
        "Moved",
        {"Location": "https://api.example.com/resource/"},
        "https://api.example.com/resource/",
    )
    assert same is not None
    same_headers = {
        name.lower(): value for name, value in same.header_items()
    }
    assert same_headers["authorization"] == "Bearer secret"
    assert same_headers["x-api-key"] == "k"

    foreign = handler.redirect_request(
        req,
        None,
        302,
        "Found",
        {"Location": "https://evil.example/next"},
        "https://evil.example/next",
    )
    assert foreign is not None
    assert not foreign.has_header("Authorization")
    assert not foreign.has_header("X-API-Key")


class _FlakyDeleteBackend(InMemoryCacheBackend[Any]):
    def __init__(self) -> None:
        super().__init__()
        self.delete_calls = 0
        self.fail_at = 0

    def delete(self, key: str) -> bool:
        self.delete_calls += 1
        if self.fail_at and self.delete_calls == self.fail_at:
            self.fail_at = 0
            raise RuntimeError("delete failed")
        return super().delete(key)


def test_invalidate_all_preserves_undeleted_keys_on_error() -> None:
    backend = _FlakyDeleteBackend()

    @cache_with_ttl(
        ttl=60,
        backend=backend,
        key_builder=lambda args, kwargs: f"k{args[0]}",
    )
    def compute(x: int) -> int:
        return x

    for x in (1, 2, 3):
        assert compute(x) == x
    backend.delete_calls = 0
    backend.fail_at = 2

    with pytest.raises(RuntimeError, match="delete failed"):
        compute.invalidate_all()

    keys = (("k1",), ("k2",), ("k3",))
    remaining = [key for (key,) in keys if backend.exists(key)]
    assert len(remaining) >= 2

    compute.invalidate_all()
    assert all(not backend.exists(key) for (key,) in keys)


class _BlockingAsyncSetBackend(InMemoryCacheBackend[Any]):
    def __init__(self) -> None:
        super().__init__()
        self.entered = asyncio.Event()
        self.release = asyncio.Event()
        self.block_once = True

    async def aset(
        self,
        key: str,
        value: Any,
        ttl: float | None = None,
        tags: list[str] | None = None,
    ) -> bool:
        if self.block_once:
            self.block_once = False
            self.entered.set()
            await self.release.wait()
        return await super().aset(key, value, ttl, tags)


class _BlockingSetBackend(InMemoryCacheBackend[Any]):
    def __init__(self) -> None:
        super().__init__()
        self.entered = threading.Event()
        self.release = threading.Event()
        self.block_once = True

    def set(
        self,
        key: str,
        value: Any,
        ttl: float | None = None,
        tags: list[str] | None = None,
    ) -> bool:
        if self.block_once:
            self.block_once = False
            self.entered.set()
            self.release.wait(timeout=2.0)
        return super().set(key, value, ttl, tags)


def test_cache_write_race_invalidation_deletes_stale_write_sync() -> None:
    backend = _BlockingSetBackend()

    @cache_with_ttl(
        ttl=60,
        backend=backend,
        cache_none=True,
        key_builder=lambda args, kwargs: "k",
    )
    def compute() -> None:
        return None

    worker = threading.Thread(target=compute)
    worker.start()
    try:
        assert backend.entered.wait(timeout=1.0)
        compute.invalidate()
    finally:
        backend.release.set()
        worker.join(timeout=2.0)

    assert backend.get_with_presence("k") == (False, None)


@pytest.mark.asyncio
async def test_cache_write_race_invalidation_deletes_stale_write_async() -> None:
    backend = _BlockingAsyncSetBackend()

    @cache_with_ttl(
        ttl=60,
        backend=backend,
        cache_none=True,
        key_builder=lambda args, kwargs: "k",
    )
    async def compute() -> None:
        return None

    task = asyncio.create_task(compute())
    try:
        await backend.entered.wait()
        await compute.ainvalidate()
    finally:
        backend.release.set()
    assert await task is None
    assert backend.get_with_presence("k") == (False, None)


def test_invalidate_tag_bumps_only_matching_active_computations() -> None:
    backend = InMemoryCacheBackend()
    started = {1: threading.Event(), 2: threading.Event()}
    release = threading.Event()

    @cache_with_ttl(
        ttl=60,
        backend=backend,
        tags=lambda x: f"tag_{x}",
        key_builder=lambda args, kwargs: f"k{args[0]}",
    )
    def compute(x: int) -> int:
        started[x].set()
        release.wait(timeout=2.0)
        return x

    threads = [
        threading.Thread(target=compute, args=(value,)) for value in (1, 2)
    ]
    for thread in threads:
        thread.start()
    try:
        for value in (1, 2):
            assert started[value].wait(timeout=1.0)
        compute.invalidate_tag("tag_1")
    finally:
        release.set()
        for thread in threads:
            thread.join(timeout=2.0)

    assert not backend.exists("k1")
    assert backend.exists("k2")
    assert backend.get("k2") == 2


def test_store_cache_clear_does_not_delete_keys_individually() -> None:
    class CountingMemoryStore(MemoryStore):
        def __init__(self) -> None:
            super().__init__()
            self.delete_calls = 0
            self.clear_calls = 0

        def delete(self, key: str) -> bool:
            self.delete_calls += 1
            return super().delete(key)

        def clear(self) -> bool:
            self.clear_calls += 1
            return super().clear()

    backend = CountingMemoryStore()
    manager = StoreManager(backend=backend)
    calls = 0

    @store_cache(store=manager, ttl=60)
    def compute(x: int) -> int:
        nonlocal calls
        calls += 1
        return x

    assert compute(1) == 1
    assert compute(2) == 2
    backend.delete_calls = 0
    backend.clear_calls = 0

    assert compute.clear() is True
    assert backend.delete_calls == 0
    assert backend.clear_calls == 1
    assert compute(1) == 1
    assert calls == 3


# ─── Round 5: provenance, redirect consent/auth/cookie/body, cache racing ───


def test_http_client_default_headers_provenance_not_leaked_on_redirect() -> None:
    httpx = pytest.importorskip("httpx")
    seen: list[tuple[str, str | None, str | None]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(
            (
                str(request.url),
                request.headers.get("x-api-key"),
                request.headers.get("authorization"),
            )
        )
        if request.url.path == "/start":
            return httpx.Response(
                302, headers={"Location": "https://evil.example/next"}
            )
        return httpx.Response(200)

    injected = httpx.Client(
        base_url="https://api.example.com",
        follow_redirects=True,
        transport=httpx.MockTransport(handler),
    )
    client = HttpClient(
        base_url="https://api.example.com",
        default_headers={
            "X-API-Key": "secret",
            "Authorization": "Bearer token",
        },
    )
    client._httpx_client = injected
    try:
        response = client.get("/start")
    finally:
        client.close()

    assert response.status_code == 200
    assert seen == [
        ("https://api.example.com/start", "secret", "Bearer token"),
        ("https://evil.example/next", None, None),
    ]


@pytest.mark.asyncio
async def test_async_http_client_default_headers_provenance_not_leaked_on_redirect() -> None:
    httpx = pytest.importorskip("httpx")
    seen: list[tuple[str, str | None, str | None]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(
            (
                str(request.url),
                request.headers.get("x-api-key"),
                request.headers.get("authorization"),
            )
        )
        if request.url.path == "/start":
            return httpx.Response(
                302, headers={"Location": "https://evil.example/next"}
            )
        return httpx.Response(200)

    injected = httpx.AsyncClient(
        base_url="https://api.example.com",
        follow_redirects=True,
        transport=httpx.MockTransport(handler),
    )
    client = AsyncHttpClient(
        base_url="https://api.example.com",
        default_headers={
            "X-API-Key": "secret",
            "Authorization": "Bearer token",
        },
    )
    client._async_client = injected
    try:
        response = await client.get("/start")
    finally:
        await client.aclose()

    assert response.status_code == 200
    assert seen == [
        ("https://api.example.com/start", "secret", "Bearer token"),
        ("https://evil.example/next", None, None),
    ]


def test_transport_does_not_follow_redirects_without_permission() -> None:
    httpx = pytest.importorskip("httpx")
    seen: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(str(request.url))
        if request.url.path == "/start":
            return httpx.Response(302, headers={"Location": "/final"})
        return httpx.Response(200)

    transport = HttpxSyncTransport(
        base_url="https://api.example.com",
        httpx_transport=httpx.MockTransport(handler),
    )
    response = transport.request("GET", "/start", headers={})
    assert response.status_code == 302
    assert seen == ["https://api.example.com/start"]

    seen.clear()
    injected = httpx.Client(
        base_url="https://api.example.com",
        transport=httpx.MockTransport(handler),
    )
    transport.client = injected
    try:
        response2 = transport.request("GET", "/start", headers={})
    finally:
        transport.close()
    assert response2.status_code == 302
    assert seen == ["https://api.example.com/start"]


@pytest.mark.asyncio
async def test_async_transport_does_not_follow_redirects_without_permission() -> None:
    httpx = pytest.importorskip("httpx")
    seen: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(str(request.url))
        if request.url.path == "/start":
            return httpx.Response(302, headers={"Location": "/final"})
        return httpx.Response(200)

    transport = HttpxAsyncTransport(
        base_url="https://api.example.com",
        httpx_transport=httpx.MockTransport(handler),
    )
    response = await transport.request("GET", "/start", headers={})
    assert response.status_code == 302
    assert seen == ["https://api.example.com/start"]


def test_transport_redirect_drops_client_auth_on_foreign_origin() -> None:
    httpx = pytest.importorskip("httpx")
    seen: list[tuple[str, str | None]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append((str(request.url), request.headers.get("authorization")))
        if request.url.path == "/start":
            return httpx.Response(302, headers={"Location": "/same"})
        if request.url.path == "/same":
            return httpx.Response(
                302, headers={"Location": "https://evil.example/next"}
            )
        return httpx.Response(200)

    injected = httpx.Client(
        base_url="https://api.example.com",
        auth=("user", "pass"),
        follow_redirects=True,
        transport=httpx.MockTransport(handler),
    )
    transport = HttpxSyncTransport(base_url="https://api.example.com")
    transport.client = injected
    try:
        response = transport.request("GET", "/start", headers={})
    finally:
        transport.close()

    basic = "Basic dXNlcjpwYXNz"
    assert response.status_code == 200
    assert seen == [
        ("https://api.example.com/start", basic),
        ("https://api.example.com/same", basic),
        ("https://evil.example/next", None),
    ]


def test_transport_redirect_uses_updated_cookie_jar() -> None:
    httpx = pytest.importorskip("httpx")
    seen: list[tuple[str, str | None]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append((str(request.url), request.headers.get("cookie")))
        if request.url.path == "/start":
            return httpx.Response(
                302,
                headers={
                    "Location": "/final",
                    "Set-Cookie": "session=new; Path=/",
                },
            )
        return httpx.Response(200)

    injected = httpx.Client(
        base_url="https://api.example.com",
        follow_redirects=True,
        transport=httpx.MockTransport(handler),
    )
    transport = HttpxSyncTransport(
        base_url="https://api.example.com",
        default_headers={"Cookie": "session=old"},
    )
    transport.client = injected
    try:
        response = transport.request("GET", "/start", headers={})
    finally:
        transport.close()

    assert response.status_code == 200
    assert "session=old" in (seen[0][1] or "")
    assert seen[1][0] == "https://api.example.com/final"
    assert "session=new" in (seen[1][1] or "")
    assert "session=old" not in (seen[1][1] or "")


def test_transport_redirect_get_conversion_removes_body_headers() -> None:
    httpx = pytest.importorskip("httpx")
    seen: list[tuple[str, str | None, str | None]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(
            (
                request.method,
                request.headers.get("content-length"),
                request.headers.get("transfer-encoding"),
            )
        )
        if request.url.path == "/start":
            return httpx.Response(302, headers={"Location": "/final"})
        return httpx.Response(200)

    injected = httpx.Client(
        base_url="https://api.example.com",
        follow_redirects=True,
        transport=httpx.MockTransport(handler),
    )
    transport = HttpxSyncTransport(base_url="https://api.example.com")
    transport.client = injected
    try:
        response = transport.request(
            "POST",
            "/start",
            headers={"Transfer-Encoding": "chunked"},
            data=b"hello",
        )
    finally:
        transport.close()

    assert response.status_code == 200
    assert seen[0][0] == "POST"
    assert seen[1][0] == "GET"
    assert seen[1][1] is None
    assert seen[1][2] is None


def test_transport_redirect_307_preserves_method_body_and_headers() -> None:
    httpx = pytest.importorskip("httpx")
    seen: list[tuple[str, bytes, str | None]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(
            (
                request.method,
                request.content,
                request.headers.get("content-type"),
            )
        )
        if request.url.path == "/start":
            return httpx.Response(307, headers={"Location": "/final"})
        return httpx.Response(200)

    injected = httpx.Client(
        base_url="https://api.example.com",
        follow_redirects=True,
        transport=httpx.MockTransport(handler),
    )
    transport = HttpxSyncTransport(base_url="https://api.example.com")
    transport.client = injected
    try:
        response = transport.request(
            "POST",
            "/start",
            headers={"Content-Type": "text/plain"},
            data=b"hello",
        )
    finally:
        transport.close()

    assert response.status_code == 200
    assert seen[1][0] == "POST"
    assert seen[1][1] == b"hello"
    assert seen[1][2] == "text/plain"


class _BlockingAfterSetBackend(InMemoryCacheBackend[Any]):
    def __init__(self) -> None:
        super().__init__()
        self.entered = threading.Event()
        self.release = threading.Event()
        self.block_once = True

    def set(
        self,
        key: str,
        value: Any,
        ttl: float | None = None,
        tags: list[str] | None = None,
    ) -> bool:
        result = super().set(key, value, ttl, tags)
        if self.block_once:
            self.block_once = False
            self.entered.set()
            self.release.wait(timeout=2.0)
        return result


def test_cache_compensation_does_not_delete_fresh_external_write() -> None:
    backend = _BlockingAfterSetBackend()

    @cache_with_ttl(
        ttl=60,
        backend=backend,
        cache_none=True,
        key_builder=lambda args, kwargs: "k",
    )
    def compute() -> None:
        return None

    worker = threading.Thread(target=compute)
    worker.start()
    try:
        assert backend.entered.wait(timeout=1.0)
        compute.invalidate()
        backend.set("k", "fresh")
    finally:
        backend.release.set()
        worker.join(timeout=2.0)

    assert backend.get_with_presence("k") == (True, "fresh")
    assert compute() == "fresh"


class _RaceTrackingBackend(InMemoryCacheBackend[Any]):
    def __init__(self, on_delete_after: Any = None) -> None:
        super().__init__()
        self.on_delete_after = on_delete_after
        self.delete_calls = 0
        self.fail_at = 0

    def delete(self, key: str) -> bool:
        self.delete_calls += 1
        if self.fail_at and self.delete_calls == self.fail_at:
            self.fail_at = 0
            raise RuntimeError("delete failed")
        result = super().delete(key)
        if self.delete_calls == 1 and self.on_delete_after is not None:
            self.on_delete_after(key)
        return result


def test_invalidate_all_retains_recreated_key_after_error() -> None:
    backend = _RaceTrackingBackend()

    @cache_with_ttl(
        ttl=60,
        backend=backend,
        key_builder=lambda args, kwargs: f"k{args[0]}",
    )
    def compute(x: int) -> str:
        return f"v{x}"

    backend.on_delete_after = lambda key: compute(int(key[1:]))
    for x in (1, 2, 3):
        assert compute(x) == f"v{x}"
    backend.delete_calls = 0
    backend.fail_at = 2

    with pytest.raises(RuntimeError, match="delete failed"):
        compute.invalidate_all()

    compute.invalidate_all()
    assert not any(backend.exists(key) for key in ("k1", "k2", "k3"))


def test_store_clear_failure_preserves_key_tracking() -> None:
    class FlakyClearStore(MemoryStore):
        def __init__(self) -> None:
            super().__init__()
            self.allow_clear = False
            self.delete_calls = 0

        def delete(self, key: str) -> bool:
            self.delete_calls += 1
            return super().delete(key)

        def clear(self) -> bool:
            if not self.allow_clear:
                return False
            return super().clear()

    backend = FlakyClearStore()
    manager = StoreManager(backend=backend)
    calls = 0

    @store_cache(store=manager, ttl=60)
    def compute(x: int) -> int:
        nonlocal calls
        calls += 1
        return x

    assert compute(1) == 1
    assert compute(2) == 2
    backend.delete_calls = 0

    assert compute.clear() is False
    assert backend.delete_calls == 0

    compute.invalidate_all()
    assert backend.delete_calls == 2
    assert compute(1) == 1
    assert calls == 3


# ─── Round 6: httpx-native redirect protections and cache versions ───────────


def test_transport_redirect_strips_client_header_auth_on_foreign_origin() -> None:
    httpx = pytest.importorskip("httpx")
    seen: list[tuple[str, str | None]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append((str(request.url), request.headers.get("authorization")))
        if request.url.path == "/start":
            return httpx.Response(
                302, headers={"Location": "https://evil.example/next"}
            )
        return httpx.Response(200)

    injected = httpx.Client(
        base_url="https://api.example.com",
        headers={"Authorization": "Bearer client-secret"},
        follow_redirects=True,
        transport=httpx.MockTransport(handler),
    )
    transport = HttpxSyncTransport(base_url="https://api.example.com")
    transport.client = injected
    try:
        response = transport.request("GET", "/start", headers={})
    finally:
        transport.close()

    assert response.status_code == 200
    assert seen == [
        ("https://api.example.com/start", "Bearer client-secret"),
        ("https://evil.example/next", None),
    ]


def test_transport_redirect_does_not_reapply_client_params() -> None:
    httpx = pytest.importorskip("httpx")
    seen: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(str(request.url))
        if request.url.path == "/start":
            return httpx.Response(
                302, headers={"Location": "https://evil.example/next"}
            )
        return httpx.Response(200)

    injected = httpx.Client(
        base_url="https://api.example.com",
        params={"api_key": "secret"},
        follow_redirects=True,
        transport=httpx.MockTransport(handler),
    )
    transport = HttpxSyncTransport(base_url="https://api.example.com")
    transport.client = injected
    try:
        response = transport.request("GET", "/start", headers={})
    finally:
        transport.close()

    assert response.status_code == 200
    assert "api_key=secret" in seen[0]
    assert seen[1] == "https://evil.example/next"


@pytest.mark.asyncio
async def test_async_transport_redirect_does_not_reapply_client_params() -> None:
    httpx = pytest.importorskip("httpx")
    seen: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(str(request.url))
        if request.url.path == "/start":
            return httpx.Response(
                302, headers={"Location": "https://evil.example/next"}
            )
        return httpx.Response(200)

    injected = httpx.AsyncClient(
        base_url="https://api.example.com",
        params={"api_key": "secret"},
        follow_redirects=True,
        transport=httpx.MockTransport(handler),
    )
    transport = HttpxAsyncTransport(base_url="https://api.example.com")
    transport.client = injected
    try:
        response = await transport.request("GET", "/start", headers={})
    finally:
        await transport.aclose()

    assert response.status_code == 200
    assert "api_key=secret" in seen[0]
    assert seen[1] == "https://evil.example/next"


def test_transport_respects_client_max_redirects() -> None:
    httpx = pytest.importorskip("httpx")
    seen: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(str(request.url))
        if request.url.path == "/start":
            return httpx.Response(302, headers={"Location": "/one"})
        if request.url.path == "/one":
            return httpx.Response(302, headers={"Location": "/two"})
        return httpx.Response(200)

    injected = httpx.Client(
        base_url="https://api.example.com",
        follow_redirects=True,
        max_redirects=1,
        transport=httpx.MockTransport(handler),
    )
    transport = HttpxSyncTransport(base_url="https://api.example.com")
    transport.client = injected
    try:
        with pytest.raises(httpx.TooManyRedirects):
            transport.request("GET", "/start", headers={})
    finally:
        transport.close()

    assert seen == [
        "https://api.example.com/start",
        "https://api.example.com/one",
    ]


@pytest.mark.parametrize("method", ["PUT", "PATCH", "DELETE"])
def test_transport_redirect_302_converts_methods_to_get(method: str) -> None:
    httpx = pytest.importorskip("httpx")
    seen: list[tuple[str, bytes]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append((request.method, request.content))
        if request.url.path == "/start":
            return httpx.Response(302, headers={"Location": "/final"})
        return httpx.Response(200)

    injected = httpx.Client(
        base_url="https://api.example.com",
        follow_redirects=True,
        transport=httpx.MockTransport(handler),
    )
    transport = HttpxSyncTransport(base_url="https://api.example.com")
    transport.client = injected
    try:
        response = transport.request(
            method, "/start", headers={}, data=b"body"
        )
    finally:
        transport.close()

    assert response.status_code == 200
    assert seen[0][0] == method
    assert seen[1][0] == "GET"
    assert seen[1][1] == b""


def test_transport_redirect_updates_host_on_foreign_origin() -> None:
    httpx = pytest.importorskip("httpx")
    seen: list[tuple[str, str | None]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append((str(request.url), request.headers.get("host")))
        if request.url.path == "/start":
            return httpx.Response(
                302, headers={"Location": "https://other.example/final"}
            )
        return httpx.Response(200)

    injected = httpx.Client(
        base_url="https://api.example.com",
        follow_redirects=True,
        transport=httpx.MockTransport(handler),
    )
    transport = HttpxSyncTransport(base_url="https://api.example.com")
    transport.client = injected
    try:
        response = transport.request(
            "GET", "/start", headers={"Host": "api.example.com"}
        )
    finally:
        transport.close()

    assert response.status_code == 200
    assert seen[1] == ("https://other.example/final", "other.example")


class _BlockingBeforeSetMemoryStore(MemoryStore):
    def __init__(self) -> None:
        super().__init__()
        self.entered = threading.Event()
        self.release = threading.Event()
        self.block_once = True

    def set(
        self, key: str, value: Any, ttl: float | None = None
    ) -> bool:
        if self.block_once:
            self.block_once = False
            self.entered.set()
            self.release.wait(timeout=2.0)
        return super().set(key, value, ttl=ttl)


def test_json_tuple_compensation_deletes_stale_write() -> None:
    backend = _BlockingBeforeSetMemoryStore()
    manager = StoreManager(backend=backend, serializer="json")
    calls = 0

    @store_cache(store=manager, ttl=60)
    def compute() -> tuple[int, int]:
        nonlocal calls
        calls += 1
        return (1, 2)

    worker = threading.Thread(target=compute)
    worker.start()
    try:
        assert backend.entered.wait(timeout=1.0)
        compute.invalidate()
    finally:
        backend.release.set()
        worker.join(timeout=2.0)

    assert calls == 1
    assert compute() == (1, 2)
    assert calls == 2


class _BlockingAfterClearMemoryStore(MemoryStore):
    def __init__(self) -> None:
        super().__init__()
        self.entered = threading.Event()
        self.release = threading.Event()
        self.block_once = True

    def clear(self) -> bool:
        result = super().clear()
        if self.block_once:
            self.block_once = False
            self.entered.set()
            self.release.wait(timeout=2.0)
        return result


def test_store_clear_does_not_reuse_removed_tracking_version() -> None:
    backend = _BlockingAfterClearMemoryStore()
    manager = StoreManager(backend=backend)
    calls = 0

    @store_cache(store=manager, ttl=60)
    def compute(x: int) -> int:
        nonlocal calls
        calls += 1
        return x

    assert compute(1) == 1
    errors: list[BaseException] = []

    def run_clear() -> None:
        try:
            compute.clear()
        except BaseException as exc:  # pragma: no cover - диагностика
            errors.append(exc)

    clear_thread = threading.Thread(target=run_clear)
    clear_thread.start()
    try:
        assert backend.entered.wait(timeout=1.0)
        compute.invalidate(1)
        assert compute(1) == 1
    finally:
        backend.release.set()
        clear_thread.join(timeout=2.0)

    assert errors == []
    assert calls == 2

    compute.invalidate_all()
    assert compute(1) == 1
    assert calls == 3


# ─── Round 7: serializer-aware compensation and actual-origin redirects ──────


def test_cache_compensation_preserves_fresh_list_on_unserialized_backend() -> None:
    backend = _BlockingAfterSetBackend()

    @cache_with_ttl(
        ttl=60,
        backend=backend,
        key_builder=lambda args, kwargs: "k",
    )
    def compute() -> tuple[int, int]:
        return (1, 2)

    worker = threading.Thread(target=compute)
    worker.start()
    try:
        assert backend.entered.wait(timeout=1.0)
        compute.invalidate()
        backend.set("k", [1, 2])
    finally:
        backend.release.set()
        worker.join(timeout=2.0)

    assert backend.get_with_presence("k") == (True, [1, 2])


def test_json_dict_key_compensation_deletes_stale_write() -> None:
    backend = _BlockingBeforeSetMemoryStore()
    manager = StoreManager(backend=backend, serializer="json")
    calls = 0

    @store_cache(store=manager, ttl=60)
    def compute() -> dict[object, int]:
        nonlocal calls
        calls += 1
        return {None: 1, True: 2}

    worker = threading.Thread(target=compute)
    worker.start()
    try:
        assert backend.entered.wait(timeout=1.0)
        compute.invalidate()
    finally:
        backend.release.set()
        worker.join(timeout=2.0)

    assert calls == 1
    assert compute() == {None: 1, True: 2}
    assert calls == 2


def test_transport_without_base_url_keeps_auth_and_cookie_on_same_origin_redirect() -> None:
    httpx = pytest.importorskip("httpx")
    seen: list[tuple[str, str | None, str | None]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(
            (
                str(request.url),
                request.headers.get("authorization"),
                request.headers.get("cookie"),
            )
        )
        if request.url.path == "/start":
            return httpx.Response(
                302,
                headers={
                    "Location": "/final",
                    "Set-Cookie": "session=abc; Path=/",
                },
            )
        return httpx.Response(200)

    injected = httpx.Client(
        base_url="https://api.example",
        headers={"Authorization": "Bearer secret"},
        follow_redirects=True,
        transport=httpx.MockTransport(handler),
    )
    transport = HttpxSyncTransport(base_url="")
    transport.client = injected
    try:
        response = transport.request("GET", "/start", headers={})
    finally:
        transport.close()

    assert response.status_code == 200
    assert seen[0][0] == "https://api.example/start"
    assert seen[0][1] == "Bearer secret"
    assert seen[1][0] == "https://api.example/final"
    assert seen[1][1] == "Bearer secret"
    assert "session=abc" in (seen[1][2] or "")


@pytest.mark.asyncio
async def test_async_transport_without_base_url_keeps_auth_and_cookie_on_same_origin_redirect() -> None:
    httpx = pytest.importorskip("httpx")
    seen: list[tuple[str, str | None, str | None]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(
            (
                str(request.url),
                request.headers.get("authorization"),
                request.headers.get("cookie"),
            )
        )
        if request.url.path == "/start":
            return httpx.Response(
                302,
                headers={
                    "Location": "/final",
                    "Set-Cookie": "session=abc; Path=/",
                },
            )
        return httpx.Response(200)

    injected = httpx.AsyncClient(
        base_url="https://api.example",
        headers={"Authorization": "Bearer secret"},
        follow_redirects=True,
        transport=httpx.MockTransport(handler),
    )
    transport = HttpxAsyncTransport(base_url="")
    transport.client = injected
    try:
        response = await transport.request("GET", "/start", headers={})
    finally:
        await transport.aclose()

    assert response.status_code == 200
    assert seen[0][0] == "https://api.example/start"
    assert seen[0][1] == "Bearer secret"
    assert seen[1][0] == "https://api.example/final"
    assert seen[1][1] == "Bearer secret"
    assert "session=abc" in (seen[1][2] or "")

# ─── Round 8: фактический origin, auth после чужого origin, opener urllib ────


def test_transport_redirect_uses_actual_first_request_origin_for_sensitive_headers() -> None:
    httpx = pytest.importorskip("httpx")
    seen: list[tuple[str, str | None]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append((str(request.url), request.headers.get("proxy-authorization")))
        if request.url.path == "/start":
            return httpx.Response(
                302, headers={"Location": "https://other.example/final"}
            )
        return httpx.Response(200)

    injected = httpx.Client(
        base_url="https://api.example",
        follow_redirects=True,
        transport=httpx.MockTransport(handler),
    )
    transport = HttpxSyncTransport(base_url="https://api.example")
    transport.client = injected
    try:
        response = transport.request(
            "GET",
            "//other.example/start",
            headers={"Proxy-Authorization": "Basic c2VjcmV0"},
        )
    finally:
        transport.close()

    assert response.status_code == 200
    assert seen == [
        ("https://api.example/start", "Basic c2VjcmV0"),
        ("https://other.example/final", None),
    ]


@pytest.mark.asyncio
async def test_async_transport_redirect_uses_actual_first_request_origin_for_sensitive_headers() -> None:
    httpx = pytest.importorskip("httpx")
    seen: list[tuple[str, str | None]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append((str(request.url), request.headers.get("proxy-authorization")))
        if request.url.path == "/start":
            return httpx.Response(
                302, headers={"Location": "https://other.example/final"}
            )
        return httpx.Response(200)

    injected = httpx.AsyncClient(
        base_url="https://api.example",
        follow_redirects=True,
        transport=httpx.MockTransport(handler),
    )
    transport = HttpxAsyncTransport(base_url="https://api.example")
    transport.client = injected
    try:
        response = await transport.request(
            "GET",
            "//other.example/start",
            headers={"Proxy-Authorization": "Basic c2VjcmV0"},
        )
    finally:
        await transport.aclose()

    assert response.status_code == 200
    assert seen == [
        ("https://api.example/start", "Basic c2VjcmV0"),
        ("https://other.example/final", None),
    ]


def test_transport_redirect_does_not_reapply_client_auth_after_foreign_origin() -> None:
    httpx = pytest.importorskip("httpx")
    seen: list[tuple[str, str | None]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append((str(request.url), request.headers.get("authorization")))
        if request.url.path == "/start":
            return httpx.Response(
                302, headers={"Location": "https://evil.example/next"}
            )
        if request.url.path == "/next":
            return httpx.Response(
                302, headers={"Location": "https://api.example.com/back"}
            )
        return httpx.Response(200)

    injected = httpx.Client(
        base_url="https://api.example.com",
        auth=("user", "pass"),
        follow_redirects=True,
        transport=httpx.MockTransport(handler),
    )
    transport = HttpxSyncTransport(base_url="https://api.example.com")
    transport.client = injected
    try:
        response = transport.request("GET", "/start", headers={})
    finally:
        transport.close()

    basic = "Basic dXNlcjpwYXNz"
    assert response.status_code == 200
    assert seen == [
        ("https://api.example.com/start", basic),
        ("https://evil.example/next", None),
        ("https://api.example.com/back", None),
    ]


@pytest.mark.asyncio
async def test_async_transport_redirect_does_not_reapply_client_auth_after_foreign_origin() -> None:
    httpx = pytest.importorskip("httpx")
    seen: list[tuple[str, str | None]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append((str(request.url), request.headers.get("authorization")))
        if request.url.path == "/start":
            return httpx.Response(
                302, headers={"Location": "https://evil.example/next"}
            )
        if request.url.path == "/next":
            return httpx.Response(
                302, headers={"Location": "https://api.example.com/back"}
            )
        return httpx.Response(200)

    injected = httpx.AsyncClient(
        base_url="https://api.example.com",
        auth=("user", "pass"),
        follow_redirects=True,
        transport=httpx.MockTransport(handler),
    )
    transport = HttpxAsyncTransport(base_url="https://api.example.com")
    transport.client = injected
    try:
        response = await transport.request("GET", "/start", headers={})
    finally:
        await transport.aclose()

    basic = "Basic dXNlcjpwYXNz"
    assert response.status_code == 200
    assert seen == [
        ("https://api.example.com/start", basic),
        ("https://evil.example/next", None),
        ("https://api.example.com/back", None),
    ]


def test_urllib_transport_inherits_installed_opener_policy(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import urllib.error
    import urllib.request

    from chutils.exceptions import HttpClientError
    from chutils.http.urllib_transport import UrllibTransport

    class _BlockingHandler(urllib.request.BaseHandler):
        handler_order = 1

        def http_open(self, req: urllib.request.Request) -> object:
            raise urllib.error.URLError("blocked by installed opener")

    installed = urllib.request.build_opener(_BlockingHandler())
    monkeypatch.setattr(urllib.request, "_opener", installed)
    transport = UrllibTransport()
    try:
        with pytest.raises(HttpClientError, match="blocked by installed opener"):
            transport.request(
                "GET", "http://api.example.com/start", headers={}
            )
    finally:
        transport.close()
