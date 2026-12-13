"""
Управление жизненным циклом приложения.

Обеспечивает механизмы регистрации функций очистки (cleanup callbacks),
которые будут выполнены при завершении работы приложения.
"""

from __future__ import annotations

import asyncio
import inspect
import logging  # chutils: ignore[ChutilsIntegrationRule]
import os
import signal
import sys
import time
from collections.abc import Awaitable, Callable
from types import TracebackType
from typing import TYPE_CHECKING, Any, Self, cast

from chutils.config import get_config_int
from chutils.logger.intercept import InterceptHandler

if TYPE_CHECKING:
    from types import FrameType

_logger = logging.getLogger(__name__)
_logger.addHandler(InterceptHandler(target_logger_name="chutils.lifecycle"))
logger = _logger  # chutils: ignore[ChutilsIntegrationRule]
"""Логгер модуля, перенаправленный через InterceptHandler в инфраструктуру chutils."""

CleanupCallback = Callable[[], Any] | Callable[[], Awaitable[Any]]
"""Тип для функций очистки."""


class LifecycleManager:
    """
    Менеджер жизненного цикла, управляющий реестром функций очистки.
    """

    def __init__(self) -> None:
        """Инициализирует LifecycleManager."""
        self._cleanup_callbacks: list[CleanupCallback] = []
        self._is_shutting_down = False
        self._cleanup_completed = False
        self._setup_done = False
        self._old_signal_handlers: dict[int, Any] = {}

    def register_cleanup(self, func: CleanupCallback) -> CleanupCallback:
        """
        Регистрирует функцию для выполнения при завершении работы.

        Функции выполняются в порядке LIFO (Last-In-First-Out).
        Поддерживаются как синхронные, так и асинхронные функции.

        Args:
            func: Функция или корутина для регистрации.

        Returns:
            Та же функция (позволяет использовать как декоратор).
        """
        if func not in self._cleanup_callbacks:
            self._cleanup_callbacks.append(func)
            logger.debug(
                "Зарегистрирована функция очистки: %s",
                func.__name__ if hasattr(func, "__name__") else str(func),
            )
        return func

    def unregister_cleanup(self, func: CleanupCallback) -> bool:
        """Удаляет функцию из реестра функций очистки.

        Args:
            func: Функция или корутина для удаления.

        Returns:
            True, если функция была найдена и удалена, иначе False.
        """
        if func in self._cleanup_callbacks:
            self._cleanup_callbacks.remove(func)
            return True
        return False

    def get_cleanup_callbacks(self) -> list[CleanupCallback]:
        """Возвращает список зарегистрированных функций в порядке LIFO.

        Returns:
            Список функций очистки в порядке LIFO.
        """
        return list(reversed(self._cleanup_callbacks))

    def setup_graceful_shutdown(self, signals: list[int] | None = None) -> None:
        """Настраивает перехват сигналов завершения работы.

        Args:
            signals: Опциональный список сигналов для отслеживания.
        """
        if self._setup_done:
            return

        target_signals: list[int] = []
        if signals is None:
            # Выбираем доступные сигналы в зависимости от платформы
            for sig_name in ("SIGINT", "SIGTERM", "SIGHUP"):
                if hasattr(signal, sig_name):
                    target_signals.append(cast(int, getattr(signal, sig_name)))
        else:
            target_signals = signals

        for sig in target_signals:
            try:
                old_handler = signal.signal(sig, self._handle_signal)
                self._old_signal_handlers[sig] = old_handler
            except (ValueError, RuntimeError) as e:
                logger.warning(
                    "Не удалось установить обработчик для сигнала %s: %s", sig, e
                )

        self._setup_done = True
        logger.debug("Настроен Graceful Shutdown для сигналов: %s", target_signals)

    def restore_signals(self) -> None:
        """Восстанавливает исходные обработчики сигналов ОС."""
        for sig, handler in self._old_signal_handlers.items():
            try:
                signal.signal(sig, handler)
            except (ValueError, RuntimeError):
                pass
        self._old_signal_handlers.clear()
        self._setup_done = False

    def _handle_signal(self, signum: int, frame: FrameType | None) -> None:
        """
        Обработчик сигнала ОС.
        """
        try:
            sig_name = signal.Signals(signum).name
        except ValueError:
            sig_name = str(signum)

        logger.info(
            "Получен сигнал %s (%s). Запускается процесс завершения работы...",
            signum,
            sig_name,
        )

        if self._is_shutting_down and not self._cleanup_completed:
            # Очистка ещё идёт — разрешаем force-kill
            logger.warning(
                "Процесс завершения ещё не завершён. Повторный сигнал -- принудительное завершение."
            )
            try:
                default_handler = signal.getsignal(signum)
                if callable(default_handler):
                    default_handler(signum, frame)
                else:
                    signal.signal(signum, signal.SIG_DFL)
                    os.kill(os.getpid(), signum)
            except Exception:
                # Fallback: exit immediately
                sys.exit(1)
            return

        self._run_cleanup()
        sys.exit(128 + signum)

    def _run_cleanup(self) -> None:
        """
        Запускает выполнение всех зарегистрированных функций очистки.
        """
        self._is_shutting_down = True

        # Получаем таймаут из конфига или используем 10 секунд по умолчанию
        timeout = get_config_int("shutdown", "timeout", 10)

        callbacks = self.get_cleanup_callbacks()
        if not callbacks:
            logger.debug("Реестр функций очистки пуст.")
            self._is_shutting_down = False
            self._cleanup_completed = True
            return

        logger.info("Выполнение функций очистки (%d)...", len(callbacks))

        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            loop = None

        if loop is not None and loop.is_running():
            # Запуск из уже работающего цикла событий: run_until_complete в нём
            # бросает RuntimeError, поэтому очистку выполняем в отдельном потоке
            # с собственным циклом — но дожидаемся её завершения, чтобы не было
            # гонки, при которой sys.exit завершает процесс до выполнения задачи.
            from concurrent.futures.thread import ThreadPoolExecutor

            with ThreadPoolExecutor(max_workers=1) as executor:
                future = executor.submit(asyncio.run, self._execute_all(callbacks, float(timeout)))
                future.result()
        else:
            asyncio.run(self._execute_all(callbacks, float(timeout)))

        self._is_shutting_down = False
        self._cleanup_completed = True

    async def _async_run_cleanup(self) -> None:
        """
        Асинхронно запускает процесс очистки ресурсов.
        """
        self._is_shutting_down = True
        timeout = get_config_int("shutdown", "timeout", 10)
        callbacks = self.get_cleanup_callbacks()
        if not callbacks:
            logger.debug("Реестр функций очистки пуст.")
            self._is_shutting_down = False
            self._cleanup_completed = True
            return

        logger.info("Выполнение функций очистки (%d)...", len(callbacks))
        await self._execute_all(callbacks, float(timeout))

        self._is_shutting_down = False
        self._cleanup_completed = True

    async def _execute_all(
        self, callbacks: list[CleanupCallback], timeout: float
    ) -> None:
        """
        Асинхронно выполняет все коллбэки с учетом общего таймаута.
        """
        start_time = time.time()

        for func in callbacks:
            elapsed = time.time() - start_time
            if elapsed >= timeout:
                logger.error(
                    "Превышен таймаут очистки (%ds). Оставшиеся функции не будут выполнены.",
                    timeout,
                )
                break

            try:
                if inspect.iscoroutinefunction(func):
                    await cast(Awaitable[Any], func())
                else:
                    # Выполняем синхронную функцию
                    cast(Callable[[], Any], func)()
                logger.debug(
                    "Успешно выполнена очистка: %s",
                    func.__name__ if hasattr(func, "__name__") else str(func),
                )
            except Exception:
                logger.exception(
                    "Ошибка при выполнении функции очистки %s",
                    func.__name__ if hasattr(func, "__name__") else str(func),
                )

    def _clear_registry(self) -> None:
        """
        Очищает реестр (в основном для тестов).
        """
        self._cleanup_callbacks.clear()
        self._is_shutting_down = False
        self._cleanup_completed = False
        self._setup_done = False


_manager = LifecycleManager()
"Глобальный экземпляр менеджера"


def register_cleanup(func: CleanupCallback) -> CleanupCallback:
    """Регистрирует функцию очистки в менеджере.

    Эта функция является публичным API для добавления колбэков, которые
    будут вызваны при завершении работы приложения.

    Args:
        func: Функция-колбэк, которую нужно зарегистрировать.
            Должна соответствовать типу CleanupCallback.

    Returns:
        Зарегистрированная функция (возвращает тот же объект для
        использования в качестве декоратора).

    Example:
        Использование в качестве декоратора:
            @register_cleanup
            async def close_db():
                await db.close()

        Использование как обычной функции:
            def cleanup_logs():
                print("Cleaning up logs...")
            register_cleanup(cleanup_logs)
    """
    return _manager.register_cleanup(func)


def unregister_cleanup(func: CleanupCallback) -> bool:
    """Удаляет функцию из реестра функций очистки.

    Args:
        func: Функция или корутина для удаления.

    Returns:
        True, если функция была найдена и удалена, иначе False.
    """
    return _manager.unregister_cleanup(func)


def setup_graceful_shutdown() -> None:
    """
    Публичный API для настройки Graceful Shutdown.

    Рекомендуется вызывать в самом начале работы приложения.
    """
    _manager.setup_graceful_shutdown()


def run_cleanup() -> None:
    """
    Выполняет все зарегистрированные функции очистки LIFO (безопасно для вызова из синхронного кода и активных Event Loop).
    """
    _manager._run_cleanup()


async def async_run_cleanup() -> None:
    """
    Асинхронно выполняет все зарегистрированные функции очистки LIFO.
    """
    await _manager._async_run_cleanup()


class AsyncLifecycleContext:
    """
    Контекстный менеджер для управления жизненным циклом ресурсов приложения.

    Поддерживает протоколы ``async with`` и ``with``.
    """

    def __init__(
        self,
        setup_signals: bool = True,
        auto_cleanup_subsystems: bool = True,
        manager: LifecycleManager | None = None,
    ) -> None:
        """Инициализирует контекстный менеджер жизненного цикла.

        Args:
            setup_signals: Автоматически перехватывать сигналы завершения ОС (SIGINT, SIGTERM).
            auto_cleanup_subsystems: Автоматически очищать подсистемы chutils (db, tasks, logger).
            manager: Опциональный менеджер жизненного цикла (по умолчанию глобальный).
        """
        self.setup_signals = setup_signals
        self.auto_cleanup_subsystems = auto_cleanup_subsystems
        self._mgr = manager or _manager

    def __enter__(self) -> Self:
        """Вход в синхронный контекстный менеджер."""
        if self.setup_signals:
            self._mgr.setup_graceful_shutdown()
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc_val: BaseException | None,
        exc_tb: TracebackType | None,
    ) -> None:
        """Выход из синхронного контекстного менеджера."""
        try:
            self._mgr._run_cleanup()
        finally:
            if self.setup_signals:
                self._mgr.restore_signals()

    async def __aenter__(self) -> Self:
        """Вход в асинхронный контекстный менеджер."""
        if self.setup_signals:
            self._mgr.setup_graceful_shutdown()
        return self

    async def __aexit__(
        self,
        exc_type: type[BaseException] | None,
        exc_val: BaseException | None,
        exc_tb: TracebackType | None,
    ) -> None:
        """Выход из асинхронного контекстного менеджера."""
        try:
            await self._mgr._async_run_cleanup()
        finally:
            if self.setup_signals:
                self._mgr.restore_signals()


def lifecycle(
    setup_signals: bool = True,
    auto_cleanup_subsystems: bool = True,
) -> AsyncLifecycleContext:
    """Возвращает контекстный менеджер для управления жизненным циклом ресурсов.

    Args:
        setup_signals: Перехватывать сигналы ОС (SIGINT, SIGTERM).
        auto_cleanup_subsystems: Очищать подсистемы chutils при выходе.

    Returns:
        Экземпляр AsyncLifecycleContext, поддерживающий `async with` и `with`.

    Example:
        ```python
        async with chutils.lifecycle(setup_signals=True):
            await app.run()
        ```
    """
    return AsyncLifecycleContext(
        setup_signals=setup_signals,
        auto_cleanup_subsystems=auto_cleanup_subsystems,
    )


async_lifecycle = lifecycle
