"""Регрессионные тесты точечных доработок после раундов ревью PR #26."""

from __future__ import annotations

import concurrent.futures
import threading
from typing import Any

import pytest

from chutils.cache.base import BaseCacheBackend
from chutils.cache.decorator import cache_with_ttl
from chutils.decorators import timeout
from chutils.exceptions import ChutilsTimeoutError
from chutils.http.orchestration import (
    AttemptTracker,
    merge_headers,
    prepare_request,
)
from chutils.http.resilience_runtime import ResilienceRuntime
from chutils.http.response import HttpResponse


def _response(status_code: int, url: str) -> HttpResponse:
    return HttpResponse(status_code, {}, b"", 0.01, url)


def test_attempt_tracker_ignores_records_from_stale_attempt() -> None:
    tracker = AttemptTracker()
    old_token = tracker.begin_attempt()
    new_token = tracker.begin_attempt()

    old_exc = RuntimeError("old")
    new_exc = RuntimeError("new")
    old_response = _response(503, "https://api.example/old")
    new_response = _response(200, "https://api.example/new")

    tracker.record(old_response, token=old_token)
    tracker.record_retry_exception(old_exc, token=old_token)
    assert tracker.last_response is None
    assert tracker.retry_exception is None

    tracker.record(new_response, token=new_token)
    tracker.record_retry_exception(new_exc, token=new_token)
    assert tracker.last_response is new_response
    assert tracker.resolve_exhausted(old_exc) is None
    assert tracker.resolve_exhausted(new_exc) is new_response


def test_attempt_tracker_begin_attempt_resets_previous_state() -> None:
    tracker = AttemptTracker()
    token = tracker.begin_attempt()
    tracker.record(_response(200, "https://api.example/old"), token=token)
    tracker.record_retry_exception(RuntimeError("old"), token=token)

    tracker.begin_attempt()

    assert tracker.last_response is None
    assert tracker.retry_exception is None


def test_merge_headers_warns_when_base_url_has_no_origin() -> None:
    with pytest.warns(UserWarning, match="base_url не задаёт origin"):
        merged = merge_headers(
            {"Authorization": "Bearer secret"},
            {"X-Request": "1"},
            base_url="",
            url="https://api.example/users",
        )

    assert merged == {"X-Request": "1"}


def test_prepare_request_warns_when_default_headers_are_dropped() -> None:
    with pytest.warns(UserWarning, match="default_headers не переданы"):
        prepared = prepare_request(
            "GET",
            "https://api.example/users",
            base_url="",
            default_headers={"Authorization": "Bearer secret"},
            headers=None,
            json_data=None,
            data=None,
            timeout=None,
            default_timeout=30.0,
        )

    assert prepared.headers == {}


def test_resilience_runtime_can_be_reused_after_close() -> None:
    runtime = ResilienceRuntime(timeout=1.0)
    try:
        assert runtime.run_sync(lambda: 1) == 1
        runtime.close()
        assert runtime.run_sync(lambda: 2) == 2
    finally:
        runtime.close()


class _DuckCache:
    """Кэш, не наследующий BaseCacheBackend и не имеющий get_with_presence."""

    def __init__(self) -> None:
        self.data: dict[str, Any] = {}

    def get(self, key: str, default: Any = None) -> Any:
        return self.data.get(key, default)

    def set(
        self,
        key: str,
        value: Any,
        ttl: float | None = None,
        tags: list[str] | None = None,
    ) -> bool:
        self.data[key] = value
        return True

    def delete(self, key: str) -> bool:
        return self.data.pop(key, None) is not None

    def clear(self) -> bool:
        self.data.clear()
        return True

    def exists(self, key: str) -> bool:
        return key in self.data

    def invalidate_tag(self, tag: str) -> None:
        pass


def test_cache_with_ttl_supports_duck_typed_backend() -> None:
    backend = _DuckCache()
    calls: list[int] = []

    @cache_with_ttl(ttl=60, backend=backend, cache_none=True)  # type: ignore[arg-type]
    def compute(x: int) -> int:
        calls.append(x)
        return x * 2

    assert compute(2) == 4
    assert compute(2) == 4
    assert calls == [2]


def test_cache_with_ttl_duck_typed_backend_caches_none() -> None:
    backend = _DuckCache()
    calls: list[int] = []

    @cache_with_ttl(ttl=60, backend=backend, cache_none=True)  # type: ignore[arg-type]
    def compute_none(x: int) -> None:
        calls.append(x)

    assert compute_none(1) is None
    assert compute_none(1) is None
    assert calls == [1]


class _SloppyBackend(BaseCacheBackend[Any]):
    """Бэкенд, чей get игнорирует default и возвращает None для промаха."""

    def __init__(self) -> None:
        self.data: dict[str, Any] = {}

    def get(self, key: str, default: Any = None) -> Any:
        return self.data.get(key)

    def set(
        self,
        key: str,
        value: Any,
        ttl: float | None = None,
        tags: list[str] | None = None,
    ) -> bool:
        self.data[key] = value
        return True

    def delete(self, key: str) -> bool:
        return self.data.pop(key, None) is not None

    def exists(self, key: str) -> bool:
        return key in self.data

    def clear(self) -> bool:
        self.data.clear()
        return True

    def invalidate_tag(self, tag: str) -> None:
        pass


def test_base_get_with_presence_checks_exists_for_none_from_sloppy_backend() -> None:
    backend = _SloppyBackend()
    assert backend.get_with_presence("missing") == (False, None)

    backend.data["none-key"] = None
    assert backend.get_with_presence("none-key") == (True, None)


def test_cache_with_ttl_works_with_sloppy_backend() -> None:
    backend = _SloppyBackend()
    calls: list[int] = []

    @cache_with_ttl(ttl=60, backend=backend, cache_none=True)
    def compute(x: int) -> int | None:
        calls.append(x)
        return None if x == 1 else x * 2

    assert compute(1) is None
    assert compute(1) is None
    assert calls == [1]

    assert compute(2) == 4
    assert compute(2) == 4
    assert calls == [1, 2]


class _RacingDuckCache(_DuckCache):
    """Duck-тип кэша, у которого exists видит конкурентную запись."""

    def __init__(self) -> None:
        super().__init__()
        self.exists_calls = 0

    def exists(self, key: str) -> bool:
        self.exists_calls += 1
        return True


def test_cache_with_ttl_duck_backend_uses_single_read_for_presence() -> None:
    backend = _RacingDuckCache()
    calls: list[int] = []

    @cache_with_ttl(ttl=60, backend=backend, cache_none=True)  # type: ignore[arg-type]
    def compute(x: int) -> int:
        calls.append(x)
        return x * 2

    assert compute(2) == 4
    assert calls == [2]
    assert backend.exists_calls == 0


class _AsyncRacingDuckCache:
    """Асинхронный duck-тип кэша с ложным срабатыванием aexists."""

    def __init__(self) -> None:
        self.data: dict[str, Any] = {}
        self.aexists_calls = 0

    async def aget(self, key: str, default: Any = None) -> Any:
        return self.data.get(key, default)

    async def aset(
        self,
        key: str,
        value: Any,
        ttl: float | None = None,
        tags: list[str] | None = None,
    ) -> bool:
        self.data[key] = value
        return True

    async def adelete(self, key: str) -> bool:
        return self.data.pop(key, None) is not None

    async def aclear(self) -> bool:
        self.data.clear()
        return True

    async def aexists(self, key: str) -> bool:
        self.aexists_calls += 1
        return True

    async def ainvalidate_tag(self, tag: str) -> None:
        pass


@pytest.mark.asyncio
async def test_async_cache_duck_backend_uses_single_read_for_presence() -> None:
    backend = _AsyncRacingDuckCache()
    calls: list[int] = []

    @cache_with_ttl(ttl=60, backend=backend, cache_none=True)  # type: ignore[arg-type]
    async def compute(x: int) -> int:
        calls.append(x)
        return x * 2

    assert await compute(3) == 6
    assert calls == [3]
    assert backend.aexists_calls == 0


def test_run_sync_cancelled_future_raises_timeout() -> None:
    runtime = ResilienceRuntime(timeout=0.05, max_concurrency=1)
    started = threading.Event()
    release = threading.Event()
    executor = runtime._get_sync_executor()
    blocker = executor.submit(lambda: (started.set(), release.wait()))
    try:
        assert started.wait(timeout=1.0)
        with pytest.raises(ChutilsTimeoutError):
            runtime.run_sync(lambda: "never", timeout=0.05)
    finally:
        release.set()
        blocker.result(timeout=1.0)
        runtime.close()


def test_timeout_decorator_cancelled_future_uses_fallback(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    class _CancelledFuture:
        def __init__(self) -> None:
            self._cancelled = False

        def cancel(self) -> bool:
            self._cancelled = True
            return True

        def cancelled(self) -> bool:
            return self._cancelled

        def done(self) -> bool:
            return True

        def result(self, timeout: float | None = None) -> Any:
            if timeout is not None:
                raise concurrent.futures.TimeoutError()
            raise concurrent.futures.CancelledError()

    class _FakeExecutor:
        def __init__(self, max_workers: int | None = None) -> None:
            pass

        def submit(
            self, func: Any, *args: Any, **kwargs: Any
        ) -> _CancelledFuture:
            return _CancelledFuture()

        def shutdown(self, wait: bool = False) -> None:
            pass

    monkeypatch.setattr(
        "concurrent.futures.thread.ThreadPoolExecutor", _FakeExecutor
    )

    @timeout(0.01, fallback="fallback")
    def slow() -> str:
        return "never"

    assert slow() == "fallback"

    @timeout(0.01)
    def slow_without_fallback() -> str:
        return "never"

    with pytest.raises(ChutilsTimeoutError):
        slow_without_fallback()
