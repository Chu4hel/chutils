"""Сервис мягкого перезапуска процесса (Graceful Restart) и освобождения портов."""

import asyncio
import os
import socket
import subprocess
import sys
import time
from collections.abc import Awaitable, Callable
from pathlib import Path
from typing import Any

from chutils import setup_logger
from chutils.reloader.models import ReloadReport, ReloadStrategy
from chutils.reloader.state_store import RestartStateStore
from chutils.reloader.transaction import ReloadTransactionTracker

logger = setup_logger("chutils.reloader.restarter")

__all__ = [
    "ProcessRestarter",
    "wait_for_port_free",
]


def wait_for_port_free(
    host: str = "127.0.0.1",
    port: int = 8080,
    timeout: float = 10.0,
) -> bool:
    """Ожидает полного закрытия и освобождения сетевого порта TCP перед стартом сервера.

    Предотвращает возникновение WinError 10048 (Address already in use) при рестарте на Windows.

    Args:
        host: Хост TCP-сервера.
        port: Номер порта TCP.
        timeout: Максимальное время ожидания в секундах.

    Returns:
        True, если порт свободен для bind, False, если таймаут истек.
    """
    deadline = time.time() + timeout
    while time.time() < deadline:
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            try:
                s.bind((host, port))
                return True
            except OSError:
                time.sleep(0.1)
    return False


class ProcessRestarter:
    """Оркестрирует безопасный перезапуск процесса приложения и персистентность состояния."""

    def __init__(
        self,
        state_store: RestartStateStore,
        transaction_tracker: ReloadTransactionTracker,
        container_getter: Callable[[], Any] | None = None,
        module_name: str | None = None,
        before_restart_hook: Callable[
            [], Awaitable[dict[str, Any] | None] | dict[str, Any] | None
        ]
        | None = None,
    ) -> None:
        """Инициализирует сервис перезапуска процесса.

        Args:
            state_store: Хранилище маркеров состояния перезапуска.
            transaction_tracker: Трекер активных транзакций самоисцеления/перезагрузки.
            container_getter: Опциональная функция для получения активного контейнера зависимостей.
            module_name: Имя запускаемого Python-модуля при рестарте (например, 'my_app').
            before_restart_hook: Опциональный асинхронный/синхронный хук перед завершением процесса.
        """
        self.state_store = state_store
        self.transaction_tracker = transaction_tracker
        self.container_getter = container_getter
        self.module_name = module_name
        self.before_restart_hook = before_restart_hook
        self._restart_in_progress: bool = False

    @property
    def is_restart_in_progress(self) -> bool:
        """Показывает, запланирован или выполняется ли в данный момент перезапуск процесса.

        Returns:
            True, если перезапуск запланирован или выполняется.
        """
        return self._restart_in_progress

    def schedule_graceful_restart(self, delay_sec: float = 1.0) -> ReloadReport:
        """Планирует отложенный мягкий перезапуск процесса сервера после завершения операций.

        Args:
            delay_sec: Задержка перед рестартом (в секундах) для отправки ответа клиенту.

        Returns:
            Отчет ReloadReport с флагом restart_scheduled=True.
        """
        if self._restart_in_progress:
            return ReloadReport(
                strategy=ReloadStrategy.GRACEFUL_RESTART,
                restart_scheduled=True,
                success=True,
                message="Перезапуск уже запланирован и ожидает выполнения.",
            )

        self._restart_in_progress = True

        async def _restart_worker() -> None:
            # 1. Ждем освобождения транзакции самоисцеления/релоада
            wait_cycles = 0
            while self.transaction_tracker.active_count > 0 and wait_cycles < 60:
                await asyncio.sleep(0.5)
                wait_cycles += 1

            # 2. Ждем завершения фоновых очередей задач (если поддерживается контейнером)
            container = self.container_getter() if self.container_getter else None
            if container and hasattr(container, "browser_action_queue"):
                q_wait = 0
                queue = container.browser_action_queue
                if hasattr(queue, "get_pending_count"):
                    while queue.get_pending_count() > 0 and q_wait < 30:
                        await asyncio.sleep(0.5)
                        q_wait += 1

            await asyncio.sleep(delay_sec)
            logger.info("⚡ Запуск Graceful Restart процесса...")

            # 3. Вызов хука очистки и корректного завершения ресурсов
            hook_metadata: dict[str, Any] | None = None
            if self.before_restart_hook is not None:
                try:
                    res = self.before_restart_hook()
                    if asyncio.iscoroutine(res):
                        hook_metadata = await res
                    elif isinstance(res, dict):
                        hook_metadata = res
                except Exception as e:
                    logger.warning(f"Ошибка выполнения before_restart_hook: {e}")

            # Резервный shutdown контейнера, если хук не задан
            if hook_metadata is None and container and hasattr(container, "shutdown"):
                try:
                    shutdown_fn = container.shutdown
                    try:
                        res = await shutdown_fn(preserve_browser=True)
                    except TypeError:
                        res = await shutdown_fn()
                    if isinstance(res, dict):
                        hook_metadata = res
                except Exception as e:
                    logger.warning(f"Ошибка shutdown перед рестартом: {e}")

            # Фиксируем маркер состояния рестарта для автопродолжения прерванных задач
            state_data: dict[str, Any] = {
                "strategy": "graceful_restart",
                "delay_sec": delay_sec,
                "in_flight_transactions": self.transaction_tracker.active_count,
            }
            if hook_metadata:
                state_data.update(hook_metadata)
                if "cdp_endpoint" in hook_metadata:
                    state_data["cdp_endpoint"] = hook_metadata["cdp_endpoint"]

            self.state_store.save_state(state_data)

            # 4. Перезапуск процесса с поддержкой Windows и модульного вызова
            try:
                python_exe = sys.executable
                mod = self.module_name

                if mod:
                    args = [python_exe, "-m", mod] + list(sys.argv[1:])
                elif (
                    sys.platform == "win32"
                    and sys.argv
                    and not Path(sys.argv[0]).exists()
                    and Path(sys.argv[0] + ".exe").exists()
                ):
                    args = [sys.argv[0] + ".exe"] + list(sys.argv[1:])
                else:
                    args = [python_exe] + list(sys.argv)

                logger.info(f"Запуск обновленного процесса: {' '.join(args)}")

                if sys.platform == "win32":
                    subprocess.Popen(args, close_fds=True)  # noqa: ASYNC220
                    # На Windows немедленно завершаем текущий процесс без вызова
                    # SystemExit в корутине asyncio, чтобы избежать ложных CancelledError в Starlette lifespan
                    os._exit(0)
                else:
                    os.execv(python_exe, args)
            except Exception as e:
                logger.critical(f"Критический сбой перезапуска процесса: {e}")
                os._exit(1)

        try:
            loop = asyncio.get_running_loop()
            loop.create_task(_restart_worker())
        except RuntimeError:
            # Если вызывается вне event loop, запускаем через отдельный поток
            asyncio.run(_restart_worker())

        msg = (
            f"Запланирован Graceful Restart сервера (задержка: {delay_sec} сек). "
            f"Интерфейс перезапустится автоматически."
        )
        logger.info(msg)
        return ReloadReport(
            strategy=ReloadStrategy.GRACEFUL_RESTART,
            restart_scheduled=True,
            success=True,
            message=msg,
        )
