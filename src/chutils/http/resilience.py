"""
Модуль chutils.http.resilience — Политика отказоустойчивости для HTTP-клиента.

Предоставляет класс `ResiliencePolicy`, который инкапсулирует настройки
retry, timeout, semaphore (max_concurrency) и circuit_breaker,
а также методы `apply_sync` и `apply_async` для применения этих политик
к произвольным вызываемым объектам.
"""

from __future__ import annotations

import asyncio
import random
import time
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor

from chutils.logger import get_logger

from .circuit_breaker import CircuitBreakerState
from .resilience_runtime import ResilienceRuntime

logger = get_logger(__name__)


class ResiliencePolicy:
    """Политика отказоустойчивости: retry, timeout, semaphore, circuit breaker.

    Применяется к произвольным синхронным (`apply_sync`) и асинхронным
    (`apply_async`) вызовам для обеспечения надёжности.

    Attributes:
        retries: Количество повторных попыток после первого отказа.
        retry_delay: Базовая задержка (сек.) между попытками.
        retry_backoff: Множитель задержки для экспоненциального отступа.
        retry_jitter: Добавлять ли случайный шум к задержке.
        retry_exceptions: Кортеж классов исключений, при которых выполняется повтор.
        retry_on_status_codes: Набор HTTP-статус-кодов, при которых выполняется повтор.
        timeout: Максимальное время выполнения вызова (сек.); None — без ограничения.
        max_concurrency: Максимальное число одновременных вызовов; None — без ограничения.
        cb_failure_threshold: Порог отказов для размыкания Circuit Breaker.
        cb_recovery_timeout: Время (сек.) до попытки восстановления Circuit Breaker.

    Example:
        ```python
        policy = ResiliencePolicy(retries=3, timeout=5.0, max_concurrency=10)
        result = policy.apply_sync(requests.get, url)
        ```
    """

    def __init__(
        self,
        *,
        retries: int = 3,
        retry_delay: float = 0.5,
        retry_backoff: float = 2.0,
        retry_jitter: bool = False,
        retry_exceptions: tuple[type[Exception], ...] = (Exception,),
        retry_on_status_codes: tuple[int, ...] = (429, 500, 502, 503, 504),
        timeout: float | None = None,
        max_concurrency: int | None = None,
        cb_failure_threshold: int = 5,
        cb_recovery_timeout: float = 30.0,
    ) -> None:
        """Инициализирует политику отказоустойчивости.

        Args:
            retries: Количество повторных попыток после первого отказа.
            retry_delay: Базовая задержка между попытками в секундах.
            retry_backoff: Множитель задержки для экспоненциального отступа.
            retry_jitter: Если True, добавляет случайный шум к задержке.
            retry_exceptions: Кортеж классов исключений, при которых выполняется retry.
            retry_on_status_codes: HTTP-статус-коды для retry (используется с extractor).
            timeout: Максимальное время выполнения вызова в секундах.
            max_concurrency: Максимальное число одновременных вызовов.
            cb_failure_threshold: Порог отказов для открытия Circuit Breaker.
            cb_recovery_timeout: Пауза перед попыткой восстановления Circuit Breaker.
        """
        self.retries = retries
        self.retry_delay = retry_delay
        self.retry_backoff = retry_backoff
        self.retry_jitter = retry_jitter
        self.retry_exceptions = retry_exceptions
        self.retry_on_status_codes = set(retry_on_status_codes)
        self.timeout = timeout
        self.max_concurrency = max_concurrency
        self.cb_failure_threshold = cb_failure_threshold
        self.cb_recovery_timeout = cb_recovery_timeout

        self._runtime = ResilienceRuntime(
            timeout=timeout,
            max_concurrency=max_concurrency,
        )
        self._cb_state = CircuitBreakerState(
            failure_threshold=cb_failure_threshold,
            recovery_timeout=cb_recovery_timeout,
        )

    @property
    def _sync_executor(self) -> ThreadPoolExecutor | None:
        """Возвращает переиспользуемый пул потоков для timeout-вызовов.

        Returns:
            Экземпляр ThreadPoolExecutor или None, если пул ещё не создан.
        """
        return self._runtime.sync_executor

    # ─── Внутренние хелперы ────────────────────────────────────────────────

    def _should_retry_exception(
        self,
        exc: Exception,
        http_error_extractor: Callable[[Exception], int] | None,
    ) -> bool:
        """Определяет, нужен ли повтор для данного исключения.

        Args:
            exc: Перехваченное исключение.
            http_error_extractor: Функция извлечения HTTP-статус-кода из исключения.

        Returns:
            True, если повтор необходим.
        """
        # Проверяем HTTP-статус-коды (приоритет перед классами исключений)
        if http_error_extractor is not None:
            try:
                code = http_error_extractor(exc)
                if code in self.retry_on_status_codes:
                    return True
            except Exception:
                pass

        return isinstance(exc, self.retry_exceptions)

    def _compute_delay(self, attempt: int, base_delay: float) -> float:
        """Вычисляет задержку перед следующей попыткой.

        Args:
            attempt: Номер текущей попытки (0-based).
            base_delay: Базовая задержка в секундах.

        Returns:
            Задержка в секундах.
        """
        delay = base_delay * (self.retry_backoff**attempt)
        if self.retry_jitter:
            delay *= random.uniform(0.5, 1.5)
        return delay

    def _check_circuit_open(self) -> None:
        """Проверяет состояние Circuit Breaker и выбрасывает ошибку, если он открыт.

        Raises:
            CircuitBreakerOpenError: Если Circuit Breaker разомкнут.
        """
        from chutils.exceptions import CircuitBreakerOpenError

        if self._cb_state.is_open:
            raise CircuitBreakerOpenError(
                "Circuit Breaker открыт. Запросы временно заблокированы."
            )

    def _register_failure_and_delay(
        self,
        exc: Exception,
        attempt: int,
        http_error_extractor: Callable[[Exception], int] | None,
        *,
        is_async: bool = False,
    ) -> float | None:
        """Фиксирует отказ попытки и вычисляет задержку перед повтором.

        Args:
            exc: Исключение текущей попытки.
            attempt: Номер текущей попытки (0-based).
            http_error_extractor: Функция извлечения HTTP-статус-кода.
            is_async: Используется ли политика в асинхронном вызове.

        Returns:
            Задержка перед повтором или None, если повтор не требуется.
        """
        if attempt >= self.retries or not self._should_retry_exception(
            exc, http_error_extractor
        ):
            # Один итоговый отказ на весь запрос, а не на каждую попытку.
            self._cb_state.record_failure()
            return None

        delay = self._compute_delay(attempt, self.retry_delay)
        logger.debug(
            "%sПопытка %d/%d не удалась (%s). Повтор через %.2f сек.",
            "Async " if is_async else "",
            attempt + 1,
            self.retries + 1,
            type(exc).__name__,
            delay,
        )
        return delay

    # ─── apply_sync ────────────────────────────────────────────────────────

    def apply_sync(
        self,
        func: Callable[..., object],
        *args: object,
        http_error_extractor: Callable[[Exception], int] | None = None,
        **kwargs: object,
    ) -> object:
        """Применяет политику к синхронному вызову.

        Оборачивает `func(*args, **kwargs)` в retry, timeout и semaphore.

        Args:
            func: Вызываемый объект.
            *args: Позиционные аргументы для `func`.
            http_error_extractor: Опциональная функция для извлечения
                HTTP-статус-кода из пойманного исключения. Используется
                для retry по `retry_on_status_codes`.
            **kwargs: Именованные аргументы для `func`.

        Returns:
            Результат `func(*args, **kwargs)`.

        Raises:
            ChutilsTimeoutError: При превышении `timeout`.
            CircuitBreakerOpenError: Если Circuit Breaker разомкнут.
            Exception: Последнее перехваченное исключение после исчерпания retry.
        """
        from chutils.exceptions import ChutilsTimeoutError

        self._check_circuit_open()

        sem = self._runtime.sync_semaphore
        state = _RetryState(self, http_error_extractor, is_async=False)

        while state.attempts_left:
            attempt = state.next_attempt()
            timeout = self._runtime.timeout
            deadline = time.monotonic() + timeout if timeout is not None else None

            def _call() -> object:
                return func(*args, **kwargs)

            acquired = False
            try:
                if sem is not None:
                    if deadline is None:
                        sem.acquire()
                    else:
                        wait_remaining = deadline - time.monotonic()
                        if wait_remaining <= 0 or not sem.acquire(
                            timeout=wait_remaining
                        ):
                            raise ChutilsTimeoutError(
                                f"Синхронный вызов не получил слот за {timeout}с.",
                                timeout=timeout,
                            )
                    acquired = True
                try:
                    run_remaining = (
                        None
                        if deadline is None
                        else max(0.0, deadline - time.monotonic())
                    )
                    result = self._runtime.run_sync(_call, timeout=run_remaining)
                finally:
                    if acquired and sem is not None:
                        sem.release()
                        acquired = False
            except Exception as exc:
                delay = state.handle_exception(exc, attempt)
                if delay is None:
                    raise
                time.sleep(delay)
            else:
                state.record_success()
                return result

        raise AssertionError(
            "Недостижимо: цикл retry завершился без возврата или исключения."
        )

    # ─── apply_async ───────────────────────────────────────────────────────

    async def apply_async(
        self,
        func: Callable[..., object],
        *args: object,
        http_error_extractor: Callable[[Exception], int] | None = None,
        **kwargs: object,
    ) -> object:
        """Применяет политику к асинхронному вызову.

        Оборачивает `await func(*args, **kwargs)` в retry, timeout и semaphore.

        Args:
            func: Асинхронный вызываемый объект (coroutine function).
            *args: Позиционные аргументы для `func`.
            http_error_extractor: Опциональная функция для извлечения
                HTTP-статус-кода из пойманного исключения.
            **kwargs: Именованные аргументы для `func`.

        Returns:
            Результат `await func(*args, **kwargs)`.

        Raises:
            ChutilsTimeoutError: При превышении `timeout`.
            CircuitBreakerOpenError: Если Circuit Breaker разомкнут.
            Exception: Последнее перехваченное исключение после исчерпания retry.
        """
        self._check_circuit_open()

        sem = self._runtime.get_async_semaphore()
        state = _RetryState(self, http_error_extractor, is_async=True)

        while state.attempts_left:
            attempt = state.next_attempt()

            async def _call() -> object:
                if sem is not None:
                    async with sem:
                        return await func(*args, **kwargs)  # type: ignore[misc]
                return await func(*args, **kwargs)  # type: ignore[misc]

            try:
                result = await self._runtime.run_async(_call)
            except Exception as exc:
                delay = state.handle_exception(exc, attempt)
                if delay is None:
                    raise
                await asyncio.sleep(delay)
            else:
                state.record_success()
                return result

        raise AssertionError(
            "Недостижимо: цикл retry завершился без возврата или исключения."
        )


class _RetryState:
    """Общее состояние цикла повторных попыток для sync/async вызовов."""

    __slots__ = ("_extractor", "_is_async", "_policy", "attempt", "attempts_left")

    def __init__(
        self,
        policy: ResiliencePolicy,
        http_error_extractor: Callable[[Exception], int] | None,
        *,
        is_async: bool,
    ) -> None:
        """Инициализирует состояние цикла.

        Args:
            policy: Политика отказоустойчивости.
            http_error_extractor: Функция извлечения HTTP-статуса из исключения.
            is_async: Признак асинхронного вызова.
        """
        self._policy = policy
        self._extractor = http_error_extractor
        self._is_async = is_async
        self.attempt = 0
        self.attempts_left = policy.retries + 1

    def next_attempt(self) -> int:
        """Выдаёт номер следующей попытки и обновляет счётчики.

        Returns:
            Номер текущей попытки (0-based).
        """
        current = self.attempt
        self.attempt += 1
        self.attempts_left -= 1
        return current

    def record_success(self) -> None:
        """Фиксирует успешное завершение попытки в Circuit Breaker."""
        self._policy._cb_state.record_success()

    def handle_exception(self, exc: Exception, attempt: int) -> float | None:
        """Обрабатывает исключение попытки и возвращает задержку перед повтором.

        Args:
            exc: Исключение текущей попытки.
            attempt: Номер текущей попытки.

        Returns:
            Задержка перед повтором или None, если повтор не нужен.

        Raises:
            Exception: Исходное исключение таймаута без повторной попытки.
        """
        from chutils.exceptions import ChutilsTimeoutError

        if isinstance(exc, (ChutilsTimeoutError, TimeoutError)):
            self._policy._cb_state.record_failure()
            raise exc

        return self._policy._register_failure_and_delay(
            exc,
            attempt,
            self._extractor,
            is_async=self._is_async,
        )
