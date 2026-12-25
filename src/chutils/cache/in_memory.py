import asyncio
import threading
from typing import TypeVar, cast

from chutils._ttl import TTLStorage

from .base import BaseCacheBackend

T = TypeVar("T")


class InMemoryCacheBackend(BaseCacheBackend[T]):
    """
    Реализация кэша в оперативной памяти на базе общего TTLStorage.

    Поддерживает TTL, потокобезопасность, теги и ленивую очистку просроченных записей.
    """

    def __init__(self) -> None:
        """Инициализирует бэкенд кэширования в памяти."""
        self._storage: TTLStorage[T] = TTLStorage()
        self._cache = self._storage.data
        self._lock: threading.Lock = self._storage.lock  # type: ignore[assignment]
        self._async_lock: asyncio.Lock | None = None
        self._key_to_tags: dict[str, set[str]] = {}
        self._tag_to_keys: dict[str, set[str]] = {}

    def _get_async_lock(self) -> asyncio.Lock:
        """Возвращает лениво созданную асинхронную блокировку.

        Returns:
            Экземпляр asyncio.Lock.
        """
        if self._async_lock is None:
            self._async_lock = asyncio.Lock()
        return self._async_lock

    def _remove_key_associations(self, key: str) -> None:
        """Внутренний метод для удаления ассоциаций ключа с тегами.

        Args:
            key: Ключ кэша.
        """
        tags = self._key_to_tags.pop(key, None)
        if tags:
            for tag in tags:
                if tag in self._tag_to_keys:
                    self._tag_to_keys[tag].discard(key)
                    if not self._tag_to_keys[tag]:
                        del self._tag_to_keys[tag]

    def get(self, key: str, default: T | None = None) -> T | None:
        """Получает значение по ключу. Если значение просрочено - удаляет его.

        Args:
            key: Ключ кэша.
            default: Значение по умолчанию, если ключ отсутствует или просрочен.

        Returns:
            Значение из кэша, default или None.
        """
        with self._lock:
            value = self._get_without_lock(key)
            return default if value is None else value

    def _get_without_lock(self, key: str) -> T | None:
        """Внутренний метод получения без блокировки (для использования внутри других методов).

        Args:
            key: Ключ кэша.

        Returns:
            Значение из кэша или None.
        """
        return cast(
            T | None,
            self._storage.get_locked(
                key, on_expire=self._remove_key_associations
            ),
        )

    def _get_presence_without_lock(self, key: str) -> tuple[bool, T | None]:
        """Возвращает значение и признак наличия записи без блокировки.

        Args:
            key: Ключ кэша.

        Returns:
            Кортеж (запись присутствует, значение).
        """
        value = self._storage.get_locked(
            key, on_expire=self._remove_key_associations
        )
        if value is not None:
            return True, cast(T | None, value)
        present = self._storage.exists_locked(
            key, on_expire=self._remove_key_associations
        )
        return present, None

    def get_with_presence(self, key: str) -> tuple[bool, T | None]:
        """Возвращает значение и признак наличия записи под блокировкой.

        Args:
            key: Ключ кэша.

        Returns:
            Кортеж (запись присутствует, значение).
        """
        with self._lock:
            return self._get_presence_without_lock(key)

    def set(
        self,
        key: str,
        value: T,
        ttl: float | None = None,
        tags: list[str] | None = None,
    ) -> bool:
        """Сохраняет значение с заданным TTL и тегами.

        Args:
            key: Ключ кэша.
            value: Сохраняемое значение.
            ttl: Время жизни записи в секундах.
            tags: Список тегов для связывания с ключом.

        Returns:
            True, если значение успешно сохранено.
        """
        with self._lock:
            if key in self._cache:
                self._remove_key_associations(key)
            self._storage.set_locked(key, value, ttl)
            if tags:
                self._key_to_tags[key] = set(tags)
                for tag in tags:
                    self._tag_to_keys.setdefault(tag, set()).add(key)
            # При каждой вставке пробуем удалить несколько просроченных ключей
            self._lazy_evict()
        return True

    def delete(self, key: str) -> bool:
        """Удаляет запись из кэша по ключу.

        Args:
            key: Ключ для удаления.

        Returns:
            True, если ключ существовал и был удалён.
        """
        with self._lock:
            existed = self._storage.delete_locked(key)
            self._remove_key_associations(key)
            return existed

    def exists(self, key: str) -> bool:
        """Проверить наличие ключа в кэше.

        Args:
            key: Ключ кэша.

        Returns:
            bool: True, если ключ существует и не просрочен.
        """
        with self._lock:
            return self._storage.exists_locked(
                key, on_expire=self._remove_key_associations
            )

    def clear(self) -> bool:
        """Полная очистка.

        Returns:
            True при успешной очистке.
        """
        with self._lock:
            self._storage.clear_locked()
            self._key_to_tags.clear()
            self._tag_to_keys.clear()
        return True

    def invalidate_tag(self, tag: str) -> None:
        """Удаляет все ключи, связанные с указанным тегом.

        Args:
            tag: Тег для инвалидации.
        """
        with self._lock:
            keys = list(self._tag_to_keys.get(tag, set()))
            for key in keys:
                self._storage.delete_locked(key)
                self._remove_key_associations(key)

    def _lazy_evict(self, limit: int = 5) -> None:
        """
        Ленивая очистка просроченных ключей.
        Проверяет ограниченное количество ключей, чтобы не блокировать поток надолго.

        Args:
            limit: Максимальное количество проверяемых ключей.
        """
        self._storage.evict_expired_locked(
            limit=limit, on_expire=self._remove_key_associations
        )

    async def aget(self, key: str, default: T | None = None) -> T | None:
        """Асинхронно получает значение по ключу.

        Args:
            key: Ключ кэша.
            default: Значение по умолчанию, если ключ отсутствует или просрочен.

        Returns:
            Значение из кэша, default или None.
        """
        async with self._get_async_lock():
            with self._lock:
                value = self._get_without_lock(key)
                return default if value is None else value

    async def aget_with_presence(self, key: str) -> tuple[bool, T | None]:
        """Асинхронно возвращает значение и признак наличия записи.

        Args:
            key: Ключ кэша.

        Returns:
            Кортеж (запись присутствует, значение).
        """
        async with self._get_async_lock():
            with self._lock:
                return self._get_presence_without_lock(key)

    async def aset(
        self,
        key: str,
        value: T,
        ttl: float | None = None,
        tags: list[str] | None = None,
    ) -> bool:
        """Асинхронно сохраняет значение с TTL и тегами.

        Args:
            key: Ключ кэша.
            value: Сохраняемое значение.
            ttl: Время жизни записи в секундах.
            tags: Список тегов для связывания с ключом.

        Returns:
            True, если значение успешно сохранено.
        """
        async with self._get_async_lock():
            with self._lock:
                if key in self._cache:
                    self._remove_key_associations(key)
                self._storage.set_locked(key, value, ttl)
                if tags:
                    self._key_to_tags[key] = set(tags)
                    for tag in tags:
                        self._tag_to_keys.setdefault(tag, set()).add(key)
                self._lazy_evict()
        return True

    async def adelete(self, key: str) -> bool:
        """Асинхронно удаляет запись из кэша по ключу.

        Args:
            key: Ключ для удаления.

        Returns:
            True, если ключ существовал и был удалён.
        """
        async with self._get_async_lock():
            with self._lock:
                existed = self._storage.delete_locked(key)
                self._remove_key_associations(key)
                return existed

    async def aexists(self, key: str) -> bool:
        """Асинхронно проверяет существование ключа в кэше.

        Args:
            key: Ключ для проверки.

        Returns:
            True, если ключ существует и не просрочен, иначе False.
        """
        async with self._get_async_lock():
            with self._lock:
                return self._storage.exists_locked(
                    key, on_expire=self._remove_key_associations
                )

    async def aclear(self) -> bool:
        """Асинхронная очистка кэша.

        Returns:
            True при успешной очистке.
        """
        async with self._get_async_lock():
            with self._lock:
                self._storage.clear_locked()
                self._key_to_tags.clear()
                self._tag_to_keys.clear()
        return True

    async def ainvalidate_tag(self, tag: str) -> None:
        """Асинхронно удаляет все ключи, связанные с указанным тегом.

        Args:
            tag: Тег для инвалидации.
        """
        async with self._get_async_lock():
            with self._lock:
                keys = list(self._tag_to_keys.get(tag, set()))
                for key in keys:
                    self._storage.delete_locked(key)
                    self._remove_key_associations(key)
