"""Контрактные тесты унифицированных интерфейсов cache и store."""

from __future__ import annotations

from typing import Any

import pytest

from chutils.cache import InMemoryCacheBackend
from chutils.store.backends.base import BaseStoreBackend


def test_in_memory_cache_sync_contract() -> None:
    cache = InMemoryCacheBackend()

    assert cache.get("missing", default="def") == "def"
    assert cache.set("k", "v", ttl=10) is True
    assert cache.get("k") == "v"
    assert cache.delete("k") is True
    assert cache.delete("k") is False
    assert cache.get("k", default="def") == "def"

    assert cache.set("a", 1) is True
    assert cache.clear() is True
    assert cache.exists("a") is False


@pytest.mark.asyncio
async def test_in_memory_cache_async_contract() -> None:
    cache = InMemoryCacheBackend()

    assert await cache.aget("missing", default="def") == "def"
    assert await cache.aset("k", "v") is True
    assert await cache.aget("k") == "v"
    assert await cache.adelete("k") is True
    assert await cache.adelete("k") is False
    assert await cache.aclear() is True


class _SyncOnlyStore(BaseStoreBackend):
    def __init__(self) -> None:
        self._data: dict[str, Any] = {}

    def get(self, key: str, default: Any = None) -> Any:
        return self._data.get(key, default)

    def set(self, key: str, value: Any, ttl: float | None = None) -> bool:
        self._data[key] = value
        return True

    def delete(self, key: str) -> bool:
        return self._data.pop(key, None) is not None

    def exists(self, key: str) -> bool:
        return key in self._data

    def clear(self) -> bool:
        self._data.clear()
        return True


@pytest.mark.asyncio
async def test_base_store_backend_async_defaults_delegate_to_sync() -> None:
    store = _SyncOnlyStore()

    assert await store.aget("missing", default=42) == 42
    assert await store.aset("k", "v") is True
    assert await store.aexists("k") is True
    assert await store.aget("k") == "v"
    assert await store.adelete("k") is True
    assert await store.adelete("k") is False
    assert await store.aclear() is True
