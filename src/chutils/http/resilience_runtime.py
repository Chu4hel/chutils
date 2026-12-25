"""
Исполнитель синхронных и асинхронных вызовов для ResiliencePolicy.

Управляет timeout, ограничением конкурентности (semaphore) и переиспользуемым
пулом потоков для синхронных timeout-вызовов.
"""

from __future__ import annotations

import asyncio
import concurrent.futures
import threading
import time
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
        self._executor_lock = threading.RLock()
        self._condition = threading.Condition(self._executor_lock)
        self._sync_executor: ThreadPoolExecutor | None = None
        self._all_executors: set[ThreadPoolExecutor] = set()
        # _active — исправные задачи, ещё не превысившие timeout;
        # _abandoned — задачи после timeout, которые ещё не завершились.
        self._active = 0
        self._abandoned = 0
        self._abandoned_limit = (
            max(1, max_concurrency) * 2 if max_concurrency is not None else 16
        )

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

    def _create_sync_executor_locked(self) -> ThreadPoolExecutor:
        """Создаёт пул потоков. Вызывается под ``_executor_lock``."""
        workers = (
            max(1, self.max_concurrency)
            if self.max_concurrency is not None
            else 16
        )
        executor = ThreadPoolExecutor(
            max_workers=workers,
            thread_name_prefix="chutils-http",
        )
        self._all_executors.add(executor)
        return executor

    def _get_sync_executor(self) -> ThreadPoolExecutor:
        """Лениво создаёт и переиспользует пул потоков для timeout-вызовов.

        Returns:
            Экземпляр ThreadPoolExecutor.
        """
        with self._executor_lock:
            if self._sync_executor is None:
                self._sync_executor = self._create_sync_executor_locked()
            return self._sync_executor

    def _submit_sync(
        self,
        func: Callable[[], object],
        *,
        deadline: float,
        timeout: float,
    ) -> tuple[
        ThreadPoolExecutor,
        concurrent.futures.Future[object],
        dict[str, str],
    ]:
        """Резервирует бюджет, получает пул и отправляет задачу.

        Если бюджет занят ещё выполняющимися исправными задачами, ожидает
        освобождения слота не дольше оставшегося deadline. Если заняты все
        слоты зависшими задачами, отказывает сразу.
        """
        from chutils.exceptions import ChutilsTimeoutError

        with self._condition:
            waited = False
            while True:
                if self._abandoned + self._active < self._abandoned_limit:
                    if waited and time.monotonic() >= deadline:
                        raise ChutilsTimeoutError(
                            f"Вызов превысил timeout={timeout}с.",
                            timeout=timeout,
                        )
                    break
                if self._active == 0:
                    raise ChutilsTimeoutError(
                        f"Исчерпан лимит зависших синхронных вызовов "
                        f"({self._abandoned_limit}).",
                        timeout=timeout,
                    )
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    raise ChutilsTimeoutError(
                        f"Вызов превысил timeout={timeout}с.",
                        timeout=timeout,
                    )
                self._condition.wait(timeout=remaining)
                waited = True

            if self._sync_executor is None:
                self._sync_executor = self._create_sync_executor_locked()
            executor = self._sync_executor
            # Резервируем место до submit, чтобы конкурентные вызовы не могли
            # превысить лимит. Бюджет освобождается при завершении Future.
            self._active += 1
            try:
                future = executor.submit(func)
            except BaseException:
                self._active = max(0, self._active - 1)
                self._condition.notify_all()
                raise

        slot: dict[str, str] = {"status": "active"}

        def _on_done(_future: object) -> None:
            self._finish_slot(slot)

        future.add_done_callback(_on_done)
        return executor, future, slot

    def _finish_slot(self, slot: dict[str, str]) -> None:
        """Освобождает резерв слота ровно один раз."""
        with self._condition:
            status = slot["status"]
            if status == "done":
                return
            if status == "active":
                self._active = max(0, self._active - 1)
            elif status == "abandoned":
                self._abandoned = max(0, self._abandoned - 1)
            slot["status"] = "done"
            self._condition.notify_all()

    def _mark_abandoned(
        self,
        future: concurrent.futures.Future[object],
        slot: dict[str, str],
    ) -> bool:
        """Переводит резерв активной задачи в счётчик зависших.

        Returns:
            True, если задача осталась незавершённой и учтена как зависшая;
            False, если она уже завершилась к моменту вызова.
        """
        with self._condition:
            if slot["status"] == "abandoned":
                return True
            if slot["status"] != "active":
                return False
            if future.done():
                self._active = max(0, self._active - 1)
                slot["status"] = "done"
                self._condition.notify_all()
                return False
            slot["status"] = "abandoned"
            self._active = max(0, self._active - 1)
            self._abandoned += 1
            self._condition.notify_all()
            return True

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
        with self._condition:
            if self._sync_executor is executor:
                self._sync_executor = None
            self._all_executors.discard(executor)
            self._condition.notify_all()
        executor.shutdown(wait=False)

    def close(self) -> None:
        """Освобождает все созданные пулы потоков."""
        with self._condition:
            executors = list(self._all_executors)
            self._all_executors.clear()
            self._sync_executor = None
            self._condition.notify_all()
        for executor in executors:
            executor.shutdown(wait=False)

    def run_sync(
        self, func: Callable[[], object], *, timeout: float | None = None
    ) -> object:
        """Выполняет синхронный вызов с учётом timeout.

        Args:
            func: Вызываемый объект без аргументов.
            timeout: Необязательный переопределяющий таймаут (обычно остаток дедлайна).

        Returns:
            Результат ``func()``.

        Raises:
            ChutilsTimeoutError: При превышении timeout.
        """
        effective_timeout = self.timeout if timeout is None else timeout
        if effective_timeout is None:
            return func()

        from chutils.exceptions import ChutilsTimeoutError

        def _guarded() -> object:
            try:
                return func()
            except TimeoutError as exc:
                raise _UserTimeoutError(exc) from exc

        deadline = time.monotonic() + effective_timeout
        executor, future, slot = self._submit_sync(
            _guarded, deadline=deadline, timeout=effective_timeout
        )
        remaining = max(0.0, deadline - time.monotonic())
        try:
            return future.result(timeout=remaining)
        except _UserTimeoutError as wrapper:
            raise wrapper.original from None
        except concurrent.futures.TimeoutError:
            future.cancel()
            if future.cancelled():
                self._mark_abandoned(future, slot)
            elif not self._mark_abandoned(future, slot):
                try:
                    return future.result()
                except _UserTimeoutError as wrapper:
                    raise wrapper.original from None
            self._discard_sync_executor(executor)
            raise ChutilsTimeoutError(
                f"Вызов превысил timeout={effective_timeout}с.",
                timeout=effective_timeout,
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
