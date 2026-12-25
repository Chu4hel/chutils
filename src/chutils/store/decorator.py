"""
Декоратор кэширования на базе StoreManager (chutils.store.decorator).

Использует общую реализацию `cache_with_ttl` через адаптер StoreManager
к интерфейсу BaseCacheBackend.
"""

from __future__ import annotations

import inspect
from collections.abc import Callable
from typing import Any

from chutils.cache.base import BaseCacheBackend
from chutils.cache.decorator import cache_with_ttl

from .manager import StoreManager

_default_store = StoreManager()


def _make_key(
    prefix: str, func: Callable[..., Any], args: tuple[Any, ...], kwargs: dict[str, Any]
) -> str:
    """Строит ключ кэша для store_cache.

    Args:
        prefix: Префикс ключа.
        func: Декорируемая функция.
        args: Позиционные аргументы вызова.
        kwargs: Именованные аргументы вызова.

    Returns:
        Строковый ключ кэша.
    """
    func_name = getattr(func, "__qualname__", func.__name__)
    raw_args = f"{args}:{sorted(kwargs.items())}"
    return f"{prefix}{func_name}:{raw_args}"


class _StoreCacheBackend(BaseCacheBackend[Any]):
    """Адаптер StoreManager к интерфейсу BaseCacheBackend."""

    def __init__(self, store: StoreManager) -> None:
        """Инициализирует адаптер.

        Args:
            store: Целевой менеджер хранилища.
        """
        self._store = store

    def normalize_for_comparison(self, value: Any) -> Any:
        """Приводит значение к форме, возвращаемой сериализатором StoreManager.

        Args:
            value: Исходное значение.

        Returns:
            Значение после round-trip сериализации или исходное значение.
        """
        serializer = getattr(self._store, "_serializer", None)
        if serializer is None:
            return value
        try:
            return serializer.loads(serializer.dumps(value))
        except Exception:
            return value

    def get_with_presence(self, key: str) -> tuple[bool, Any]:
        """Извлекает значение и признак успешного чтения.

        Args:
            key: Ключ записи.

        Returns:
            Кортеж (успешно прочитано, значение).
        """
        return self._store.get_with_presence(key)

    def get(self, key: str, default: Any = None) -> Any:
        """Извлекает значение из StoreManager.

        Args:
            key: Ключ записи.
            default: Значение по умолчанию.

        Returns:
            Значение или default.
        """
        return self._store.get(key, default)

    def set(
        self,
        key: str,
        value: Any,
        ttl: float | None = None,
        tags: list[str] | None = None,
    ) -> bool:
        """Сохраняет значение в StoreManager.

        Args:
            key: Ключ записи.
            value: Сохраняемое значение.
            ttl: Время жизни в секундах.
            tags: Не используется адаптером StoreManager.

        Returns:
            True при успешном сохранении.
        """
        return self._store.set(key, value, ttl=ttl)

    def delete(self, key: str) -> bool:
        """Удаляет значение из StoreManager.

        Args:
            key: Ключ записи.

        Returns:
            True, если ключ существовал.
        """
        return self._store.delete(key)

    def exists(self, key: str) -> bool:
        """Проверяет наличие ключа в StoreManager.

        Args:
            key: Ключ записи.

        Returns:
            True, если ключ существует.
        """
        return self._store.exists(key)

    def clear(self) -> bool:
        """Очищает StoreManager.

        Returns:
            True при успешной очистке.
        """
        return self._store.clear()

    def invalidate_tag(self, tag: str) -> None:
        """Заглушка инвалидации по тегу для StoreManager.

        Args:
            tag: Тег для инвалидации.
        """

    async def aget_with_presence(self, key: str) -> tuple[bool, Any]:
        """Асинхронно извлекает значение и признак успешного чтения.

        Args:
            key: Ключ записи.

        Returns:
            Кортеж (успешно прочитано, значение).
        """
        return await self._store.aget_with_presence(key)

    async def aget(self, key: str, default: Any = None) -> Any:
        """Асинхронно извлекает значение из StoreManager.

        Args:
            key: Ключ записи.
            default: Значение по умолчанию.

        Returns:
            Значение или default.
        """
        return await self._store.aget(key, default)

    async def aset(
        self,
        key: str,
        value: Any,
        ttl: float | None = None,
        tags: list[str] | None = None,
    ) -> bool:
        """Асинхронно сохраняет значение в StoreManager.

        Args:
            key: Ключ записи.
            value: Сохраняемое значение.
            ttl: Время жизни в секундах.
            tags: Не используется адаптером StoreManager.

        Returns:
            True при успешном сохранении.
        """
        return await self._store.aset(key, value, ttl=ttl)

    async def adelete(self, key: str) -> bool:
        """Асинхронно удаляет значение из StoreManager.

        Args:
            key: Ключ записи.

        Returns:
            True, если ключ существовал.
        """
        return await self._store.adelete(key)

    async def aexists(self, key: str) -> bool:
        """Асинхронно проверяет наличие ключа в StoreManager.

        Args:
            key: Ключ записи.

        Returns:
            True, если ключ существует.
        """
        return await self._store.aexists(key)

    async def aclear(self) -> bool:
        """Асинхронно очищает StoreManager.

        Returns:
            True при успешной очистке.
        """
        return await self._store.aclear()

    async def ainvalidate_tag(self, tag: str) -> None:
        """Заглушка асинхронной инвалидации по тегу.

        Args:
            tag: Тег для инвалидации.
        """


def store_cache(
    store: StoreManager | None = None,
    ttl: float = 60,
    key_prefix: str = "cache:",
) -> Callable[..., Any]:
    """Декоратор для кэширования результатов вызова функций через StoreManager.

    Использует общую реализацию `cache_with_ttl` с адаптером StoreManager,
    сохраняя префиксный формат ключей и методы инвалидации.

    Args:
        store: Экземпляр StoreManager (по умолчанию локальный in-memory StoreManager).
        ttl: Время жизни кэша в секундах.
        key_prefix: Префикс ключей кэша.

    Returns:
        Обернутая функция с методами инвалидации.
    """
    target_store = store or _default_store
    adapter = _StoreCacheBackend(target_store)

    def decorator(func: Callable[..., Any]) -> Callable[..., Any]:
        def key_builder(args: tuple[Any, ...], kwargs: dict[str, Any]) -> str:
            return _make_key(key_prefix, func, args, kwargs)

        wrapper: Callable[..., Any] = cache_with_ttl(
            ttl=ttl,
            backend=adapter,
            sliding=False,
            key_builder=key_builder,
            cache_none=True,
        )(func)

        prepare_clear = getattr(wrapper, "_prepare_clear")
        finish_clear = getattr(wrapper, "_finish_clear")

        if inspect.iscoroutinefunction(func):

            async def aclear() -> bool:
                clear_token = prepare_clear()
                result = await target_store.aclear()
                if result:
                    finish_clear(clear_token)
                return result

            wrapper.aclear = aclear  # type: ignore[attr-defined]
        else:

            def clear() -> bool:
                clear_token = prepare_clear()
                result = target_store.clear()
                if result:
                    finish_clear(clear_token)
                return result

            wrapper.clear = clear  # type: ignore[attr-defined]

        return wrapper

    return decorator
