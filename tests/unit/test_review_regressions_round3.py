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
from chutils.http.urllib_transport import UrllibTransport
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


def test_urllib_transport_redirect_does_not_copy_headers() -> None:
    captured: dict[str, urllib.request.Request] = {}

    def fake_urlopen(req: urllib.request.Request, timeout: float | None = None) -> Any:
        captured["req"] = req
        resp = MagicMock()
        resp.status = 200
        resp.headers = {}
        resp.read.return_value = b"ok"
        resp.url = "https://api.example.com/start"
        resp.__enter__ = lambda s: s
        resp.__exit__ = MagicMock(return_value=False)
        return resp

    transport = UrllibTransport()
    with patch("urllib.request.urlopen", side_effect=fake_urlopen):
        result = transport.request(
            "GET",
            "https://api.example.com/start",
            headers={"Authorization": "Bearer secret", "X-API-Key": "k"},
        )

    assert result.status_code == 200
    req = captured["req"]
    initial_headers = {
        name.lower(): value for name, value in req.header_items()
    }
    assert initial_headers["authorization"] == "Bearer secret"
    assert initial_headers["x-api-key"] == "k"
    new_req = urllib.request.HTTPRedirectHandler().redirect_request(
        req,
        None,
        302,
        "Found",
        {"Location": "https://evil.example/next"},
        "https://evil.example/next",
    )
    assert new_req is not None
    assert not new_req.has_header("Authorization")
    assert not new_req.has_header("X-API-Key")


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
