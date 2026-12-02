"""Трекер активных транзакций горячей перезагрузки и синхронизации с перезапуском."""

from collections.abc import AsyncGenerator, Generator
from contextlib import asynccontextmanager, contextmanager

__all__ = [
    "HealingTransactionTracker",
    "ReloadTransactionTracker",
]


class ReloadTransactionTracker:
    """Отслеживает активные транзакции самоисцеления/перезагрузки для предотвращения гонок с рестартом."""

    def __init__(self) -> None:
        """Инициализирует трекер транзакций."""
        self._active_transactions: int = 0

    @property
    def is_active(self) -> bool:
        """Показывает, выполняется ли в текущий момент транзакция.

        Returns:
            True, если выполняется транзакция, иначе False.
        """
        return self._active_transactions > 0

    @property
    def active_count(self) -> int:
        """Возвращает текущее количество активных транзакций.

        Returns:
            Число активных транзакций.
        """
        return self._active_transactions

    @active_count.setter
    def active_count(self, value: int) -> None:
        """Устанавливает количество активных транзакций.

        Args:
            value: Новое значение счетчика.
        """
        self._active_transactions = max(0, value)

    @contextmanager
    def transaction(self) -> Generator[None, None, None]:
        """Синхронный контекстный менеджер блокировки перезапуска во время транзакции.

        Yields:
            None.
        """
        self._active_transactions += 1
        try:
            yield
        finally:
            self._active_transactions = max(0, self._active_transactions - 1)

    @asynccontextmanager
    async def async_transaction(self) -> AsyncGenerator[None, None]:
        """Асинхронный контекстный менеджер блокировки перезапуска во время транзакции.

        Yields:
            None.
        """
        self._active_transactions += 1
        try:
            yield
        finally:
            self._active_transactions = max(0, self._active_transactions - 1)


HealingTransactionTracker = ReloadTransactionTracker
"""Алиас класса ReloadTransactionTracker для обратной совместимости."""
