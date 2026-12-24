"""
Общее потокобезопасное in-memory хранилище значений с TTL.

Используется бэкендами `chutils.cache` и `chutils.store`, чтобы не дублировать
логику словаря, проверки срока действия и блокировок.
"""

from __future__ import annotations

import threading
import time
from collections.abc import Callable
from typing import Any, Generic, TypeVar

T = TypeVar("T")


class TTLStorage(Generic[T]):
    """Потокобезопасное key-value хранилище с поддержкой TTL."""

    def __init__(self, *, use_rlock: bool = False) -> None:
        """Инициализирует пустое хранилище.

        Args:
            use_rlock: Использовать реентерабельную блокировку вместо обычной.
        """
        self._data: dict[str, tuple[T, float | None]] = {}
        self._lock: threading.RLock | threading.Lock = (
            threading.RLock() if use_rlock else threading.Lock()
        )

    @property
    def lock(self) -> threading.RLock | threading.Lock:
        """Возвращает блокировку хранилища.

        Returns:
            Объект блокировки threading.
        """
        return self._lock

    @property
    def data(self) -> dict[str, tuple[T, float | None]]:
        """Возвращает внутренний словарь данных.

        Returns:
            Словарь вида key -> (value, expires_at).
        """
        return self._data

    @staticmethod
    def is_expired(expires_at: float | None) -> bool:
        """Проверяет, истёк ли срок действия записи.

        Args:
            expires_at: Временная метка истечения или None для вечной записи.

        Returns:
            True, если срок действия истёк.
        """
        return expires_at is not None and expires_at < time.time()

    def get_locked(
        self,
        key: str,
        default: Any = None,
        *,
        on_expire: Callable[[str], None] | None = None,
    ) -> Any:
        """Извлекает значение без захвата блокировки.

        Args:
            key: Ключ записи.
            default: Значение по умолчанию для отсутствующей/просроченной записи.
            on_expire: Опциональный колбэк при удалении просроченной записи.

        Returns:
            Значение записи или default.
        """
        if key not in self._data:
            return default
        value, expires_at = self._data[key]
        if self.is_expired(expires_at):
            del self._data[key]
            if on_expire is not None:
                on_expire(key)
            return default
        return value

    def set_locked(self, key: str, value: T, ttl: float | None = None) -> bool:
        """Сохраняет значение без захвата блокировки.

        Args:
            key: Ключ записи.
            value: Сохраняемое значение.
            ttl: Время жизни в секундах или None для вечного хранения.

        Returns:
            True при успешном сохранении.
        """
        expires_at = time.time() + ttl if ttl is not None else None
        self._data[key] = (value, expires_at)
        return True

    def delete_locked(self, key: str) -> bool:
        """Удаляет запись без захвата блокировки.

        Args:
            key: Ключ записи.

        Returns:
            True, если ключ существовал.
        """
        existed = key in self._data
        self._data.pop(key, None)
        return existed

    def exists_locked(
        self,
        key: str,
        *,
        on_expire: Callable[[str], None] | None = None,
    ) -> bool:
        """Проверяет наличие записи без захвата блокировки.

        Args:
            key: Ключ записи.
            on_expire: Опциональный колбэк при удалении просроченной записи.

        Returns:
            True, если запись существует и не просрочена.
        """
        if key not in self._data:
            return False
        _, expires_at = self._data[key]
        if self.is_expired(expires_at):
            del self._data[key]
            if on_expire is not None:
                on_expire(key)
            return False
        return True

    def clear_locked(self) -> None:
        """Очищает хранилище без захвата блокировки."""
        self._data.clear()

    def evict_expired_locked(
        self,
        limit: int = 5,
        *,
        on_expire: Callable[[str], None] | None = None,
    ) -> None:
        """Удаляет ограниченное число просроченных записей.

        Args:
            limit: Максимальное количество проверяемых ключей за вызов.
            on_expire: Опциональный колбэк при удалении просроченной записи.
        """
        now = time.time()
        for key in list(self._data.keys())[:limit]:
            _, expires_at = self._data[key]
            if expires_at is not None and expires_at < now:
                del self._data[key]
                if on_expire is not None:
                    on_expire(key)
