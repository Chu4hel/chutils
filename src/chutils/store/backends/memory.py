"""
Потокобезопасный In-Memory бэкенд для chutils.store.
"""

from __future__ import annotations

from typing import Any

from chutils._ttl import TTLStorage

from .base import BaseStoreBackend


class MemoryStore(BaseStoreBackend):
    """Потокобезопасный in-memory бэкенд хранилища с поддержкой TTL."""

    def __init__(self) -> None:
        self._storage: TTLStorage[Any] = TTLStorage(use_rlock=True)
        self._store = self._storage.data
        self._lock = self._storage.lock

    def _is_expired(self, expires_at: float | None) -> bool:
        """Проверяет, истёк ли срок действия записи.

        Args:
            expires_at: Временная метка истечения или None.

        Returns:
            True, если срок действия истёк.
        """
        return self._storage.is_expired(expires_at)

    def get(self, key: str, default: Any = None) -> Any:
        """Извлекает значение по ключу (синхронно).

        Args:
            key: Ключ записи.
            default: Значение по умолчанию, если ключ не найден или просрочен.

        Returns:
            Сохраненное значение или default.
        """
        with self._lock:
            return self._storage.get_locked(key, default)

    def set(self, key: str, value: Any, ttl: float | None = None) -> bool:
        """Сохраняет значение по ключу с опциональным TTL (синхронно).

        Args:
            key: Ключ записи.
            value: Сохраняемое значение.
            ttl: Время жизни записи в секундах.

        Returns:
            True, если запись успешно сохранена.
        """
        with self._lock:
            return self._storage.set_locked(key, value, ttl)

    def delete(self, key: str) -> bool:
        """Удаляет запись по ключу (синхронно).

        Args:
            key: Ключ записи.

        Returns:
            True, если ключ существовал и был удален.
        """
        with self._lock:
            return self._storage.delete_locked(key)

    def exists(self, key: str) -> bool:
        """Проверяет существование ключа (синхронно).

        Args:
            key: Ключ записи.

        Returns:
            True, если ключ существует и не просрочен.
        """
        with self._lock:
            return self._storage.exists_locked(key)

    def clear(self) -> bool:
        """Полностью очищает хранилище (синхронно).

        Returns:
            True при успешной очистке.
        """
        with self._lock:
            self._storage.clear_locked()
        return True
