"""
Исполнитель синхронных и асинхронных вызовов для ResiliencePolicy.

Управляет timeout, ограничением конкурентности (semaphore) и переиспользуемым
пулом потоков для синхронных timeout-вызовов.
"""

from __future__ import annotations

import asyncio
import concurrent.futures
import threading
from collections.abc import Awaitable, Callable
from concurrent.futures import ThreadPoolExecutor


class ResilienceRuntime:
    """Управляет timeout, semaphore и пулом потоков для ResiliencePolicy.

    Args:
        timeout: Максимальное время выполнения вызова в секундах.
        max_concurrency: Максимальное число одновременных вызовов.
    """

    def __init__(
        self,
        *,
        timeout: float | None = None,
        max_concurrency: int | None = None,
    ) -> None:
        """Инициализирует исполнитель политики.

        Args:
            timeout: Максимальное время выполнения вызова в секундах.
            max_concurrency: Максимальное число одновременных вызовов.
        """
        self.timeout = timeout
        self.max_concurrency = max_concurrency

        # Синхронный семафор
        self._semaphore: threading.Semaphore | None = (
            threading.Semaphore(max_concurrency)
            if max_concurrency is not None
            else None
        )
        # Асинхронный семафор создаётся лениво (в event loop)
        self._async_semaphore: asyncio.Semaphore | None = None

        # Переиспользуемый пул потоков для синхронного timeout
        self._executor_lock = threading.Lock()
        self._sync_executor: ThreadPoolExecutor | None = None

    @property
    def sync_semaphore(self) -> threading.Semaphore | None:
        """Синхронный семафор ограничения конкурентности.

        Returns:
            Экземпляр threading.Semaphore или None.
        """
        return self._semaphore

    @property
    def sync_executor(self) -> ThreadPoolExecutor | None:
        """Переиспользуемый пул потоков для timeout-вызовов.

        Returns:
            Экземпляр ThreadPoolExecutor или None, если пул ещё не создан.
        """
        return self._sync_executor

    def _get_sync_executor(self) -> ThreadPoolExecutor:
        """Лениво создаёт и переиспользует пул потоков для timeout-вызовов.

        Returns:
            Экземпляр ThreadPoolExecutor.
        """
        executor = self._sync_executor
        if executor is None:
            with self._executor_lock:
                executor = self._sync_executor
                if executor is None:
                    workers = (
                        max(1, self.max_concurrency)
                        if self.max_concurrency is not None
                        else 16
                    )
                    executor = ThreadPoolExecutor(
                        max_workers=workers,
                        thread_name_prefix="chutils-http",
                    )
                    self._sync_executor = executor
        return executor

    def get_async_semaphore(self) -> asyncio.Semaphore | None:
        """Лениво создаёт asyncio.Semaphore при первом async-вызове.

        Returns:
            Экземпляр asyncio.Semaphore или None, если ограничение не задано.
        """
        if self.max_concurrency is None:
            return None
        if self._async_semaphore is None:
            self._async_semaphore = asyncio.Semaphore(self.max_concurrency)
        return self._async_semaphore

    def _discard_sync_executor(self, executor: ThreadPoolExecutor) -> None:
        """Заменяет пул после timeout, чтобы зависший вызов не блокировал новые.

        Args:
            executor: Пул, в котором произошёл timeout.
        """
        with self._executor_lock:
            if self._sync_executor is executor:
                self._sync_executor = None
        executor.shutdown(wait=False)

    def close(self) -> None:
        """Освобождает пул потоков, если он был создан."""
        with self._executor_lock:
            executor = self._sync_executor
            self._sync_executor = None
        if executor is not None:
            executor.shutdown(wait=False)

    def run_sync(self, func: Callable[[], object]) -> object:
        """Выполняет синхронный вызов с учётом timeout.

        Args:
            func: Вызываемый объект без аргументов.

        Returns:
            Результат ``func()``.

        Raises:
            ChutilsTimeoutError: При превышении timeout.
        """
        if self.timeout is None:
            return func()

        from chutils.exceptions import ChutilsTimeoutError

        executor = self._get_sync_executor()
        try:
            future = executor.submit(func)
        except RuntimeError:
            executor = self._get_sync_executor()
            future = executor.submit(func)
        try:
            return future.result(timeout=self.timeout)
        except concurrent.futures.TimeoutError:
            if future.done():
                # Исключение TimeoutError пришло из самой func, а не от таймаута.
                raise
            future.cancel()
            self._discard_sync_executor(executor)
            raise ChutilsTimeoutError(
                f"Вызов превысил timeout={self.timeout}с.",
                timeout=self.timeout,
            )

    async def run_async(self, func: Callable[[], Awaitable[object]]) -> object:
        """Выполняет асинхронный вызов с учётом timeout.

        Args:
            func: Фабрика корутины без аргументов.

        Returns:
            Результат выполнения корутины.

        Raises:
            ChutilsTimeoutError: При превышении timeout.
        """
        if self.timeout is None:
            return await func()

        from chutils.exceptions import ChutilsTimeoutError

        async def _guarded() -> object:
            try:
                return await func()
            except TimeoutError as exc:
                raise _UserTimeoutError(exc) from exc

        try:
            return await asyncio.wait_for(_guarded(), timeout=self.timeout)
        except _UserTimeoutError as wrapper:
            raise wrapper.original from None
        except TimeoutError:
            raise ChutilsTimeoutError(
                f"Async-вызов превысил timeout={self.timeout}с.",
                timeout=self.timeout,
            )


class _UserTimeoutError(Exception):
    """Внутренняя обёртка, отличающая TimeoutError из func от таймаута политики."""

    def __init__(self, original: TimeoutError) -> None:
        """Сохраняет исходное исключение пользователя.

        Args:
            original: TimeoutError, брошенный внутри func().
        """
        super().__init__(str(original))
        self.original = original
