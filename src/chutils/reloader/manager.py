"""Менеджер горячей перезагрузки (In-Memory Hot-Swap и Graceful Restart)."""

from collections.abc import Callable
from pathlib import Path
from typing import Any

from chutils import setup_logger
from chutils.reloader.models import ReloadReport, ReloadStrategy
from chutils.reloader.resolver import ModuleDependencyResolver
from chutils.reloader.restarter import ProcessRestarter, wait_for_port_free
from chutils.reloader.state_store import RestartStateStore
from chutils.reloader.swapper import InMemorySwapper
from chutils.reloader.transaction import ReloadTransactionTracker

logger = setup_logger("chutils.reloader.manager")

__all__ = [
    "HotReloadManager",
    "wait_for_port_free",
]


class HotReloadManager:
    """Фасад подсистемы горячей замены модулей и безопасного перезапуска процессов."""

    def __init__(
        self,
        root_dir: Path | str = ".",
        container_getter: Callable[[], Any] | None = None,
        state_file: Path | str = "data/restart_marker.json",
        critical_modules: list[tuple[str, str, str]] | None = None,
        app_prefixes: tuple[str, ...] | None = None,
        restart_markers: tuple[str, ...] | None = None,
        skip_patterns: tuple[str, ...] | None = None,
        rebind_hook: Callable[[Any, dict[str, Any], list[str]], list[str]]
        | None = None,
        migration_hook: Callable[[Any, list[str]], int] | None = None,
        health_check_hook: Callable[[Any | None, list[str]], bool] | None = None,
        module_name: str | None = None,
    ) -> None:
        """Инициализирует фасад менеджера перезагрузки.

        Args:
            root_dir: Корневой каталог проекта.
            container_getter: Опциональная функция для получения активного DI-контейнера.
            state_file: Путь к файлу персистентности маркера состояния перезапуска.
            critical_modules: Приоритетный список кортежей (module_name, class_name, container_attr).
            app_prefixes: Префиксы модулей приложения для сканирования зависимостей.
            restart_markers: Маркеры путей файлов, требующих рестарта процесса.
            skip_patterns: Маркеры путей файлов, не требующих перезагрузки.
            rebind_hook: Опциональный хук для перепривязки сервисов в контейнере.
            migration_hook: Опциональный хук для миграции моделей данных.
            health_check_hook: Опциональный хук проверки целостности после перезагрузки.
            module_name: Имя Python-модуля при рестарте процесса (-m <name>).
        """
        self.root_dir = Path(root_dir).resolve()
        self.container_getter = container_getter
        self.state_file = Path(state_file)

        # Компоненты подсистемы hot_reload
        self.resolver = ModuleDependencyResolver(
            root_dir=self.root_dir,
            app_prefixes=app_prefixes,
            restart_markers=restart_markers,
            skip_patterns=skip_patterns,
        )
        self.state_store = RestartStateStore(state_file=self.state_file)
        self.transaction_tracker = ReloadTransactionTracker()
        self.swapper = InMemorySwapper(
            resolver=self.resolver,
            container_getter=self.container_getter,
            critical_modules=critical_modules,
            rebind_hook=rebind_hook,
            migration_hook=migration_hook,
            health_check_hook=health_check_hook,
        )
        self.restarter = ProcessRestarter(
            state_store=self.state_store,
            transaction_tracker=self.transaction_tracker,
            container_getter=self.container_getter,
            module_name=module_name,
        )

    # =========================================================================
    # Маркер состояния рестарта
    # =========================================================================

    def save_restart_state(self, metadata: dict[str, Any] | None = None) -> None:
        """Сохраняет маркер запланированного перезапуска для восстановления активных задач.

        Args:
            metadata: Опциональный контекст перезапуска (причина, ID активных задач).
        """
        self.state_store.save_state(metadata)

    def get_restart_state(self) -> dict[str, Any] | None:
        """Считывает сохраненный маркер состояния предыдущего перезапуска.

        Returns:
            Словарь состояния или None, если маркер отсутствует.
        """
        return self.state_store.get_state()

    def clear_restart_state(self) -> None:
        """Удаляет маркер состояния рестарта после завершения восстановления."""
        self.state_store.clear_state()

    # =========================================================================
    # Управление транзакциями и блокировками
    # =========================================================================

    @property
    def is_transaction_active(self) -> bool:
        """Показывает, выполняется ли в текущий момент транзакция.

        Returns:
            True, если выполняется транзакция, иначе False.
        """
        return self.transaction_tracker.is_active

    @property
    def active_transactions_count(self) -> int:
        """Возвращает количество активных транзакций.

        Returns:
            Количество активных транзакций.
        """
        return self.transaction_tracker.active_count

    def transaction(self) -> Any:
        """Синхронный контекстный менеджер блокировки перезапуска.

        Returns:
            Контекстный менеджер.
        """
        return self.transaction_tracker.transaction()

    def async_transaction(self) -> Any:
        """Асинхронный контекстный менеджер блокировки перезапуска.

        Returns:
            Асинхронный контекстный менеджер.
        """
        return self.transaction_tracker.async_transaction()

    # =========================================================================
    # Анализ и классификация изменений
    # =========================================================================

    def classify_files(self, files: list[Path | str]) -> ReloadStrategy:
        """Определяет необходимую стратегию перезагрузки на основе списка затронутых файлов.

        Args:
            files: Список путей к измененным файлам.

        Returns:
            ReloadStrategy (HOT_SWAP, GRACEFUL_RESTART или NONE).
        """
        return self.resolver.classify_files(files)

    # =========================================================================
    # Выполнение горячей замены (In-Memory Hot-Swap) и откат
    # =========================================================================

    @property
    def can_rollback_hot_swap(self) -> bool:
        """Показывает, доступен ли сохраненный снимок для ручного отката Hot-Swap.

        Returns:
            True, если снимок есть, иначе False.
        """
        return self.swapper.can_rollback

    def reload_modules(self, files: list[Path | str] | None = None) -> ReloadReport:
        """Выполняет горячую замену модулей в ОЗУ без перезапуска процесса.

        Args:
            files: Опциональный список конкретных измененных файлов.

        Returns:
            Отчет ReloadReport с перечнем перезагруженных модулей и сервисов.
        """
        return self.swapper.apply_hot_swap(files=files)

    def apply_hot_swap(self, files: list[Path | str] | None = None) -> ReloadReport:
        """Алиас для reload_modules для единообразия API с In-Memory Swapper.

        Args:
            files: Опциональный список конкретных измененных файлов.

        Returns:
            Отчет ReloadReport.
        """
        return self.swapper.apply_hot_swap(files=files)

    def rollback_hot_swap(self) -> ReloadReport:
        """Вручную откатывает последнюю горячую перезагрузку к стабильному снимку в памяти.

        Returns:
            Отчет ReloadReport с результатами восстановления состояния.
        """
        return self.swapper.rollback_hot_swap()

    # =========================================================================
    # Мягкий перезапуск процесса (Graceful Restart)
    # =========================================================================

    def schedule_graceful_restart(self, delay_sec: float = 1.0) -> ReloadReport:
        """Планирует отложенный мягкий перезапуск процесса сервера после завершения операций.

        Args:
            delay_sec: Задержка перед рестартом (в секундах) для отправки ответа клиенту.

        Returns:
            Отчет ReloadReport с флагом restart_scheduled=True.
        """
        return self.restarter.schedule_graceful_restart(delay_sec=delay_sec)

    # =========================================================================
    # Комплексное применение стратегии
    # =========================================================================

    def execute_reload_strategy(
        self,
        strategy: ReloadStrategy,
        files: list[Path | str] | None = None,
        delay_sec: float = 1.0,
    ) -> ReloadReport:
        """Выполняет соответствующее действие согласно выбранной стратегии перезагрузки.

        Args:
            strategy: Выбранная стратегия (NONE, HOT_SWAP или GRACEFUL_RESTART).
            files: Список измененных файлов.
            delay_sec: Задержка для мягкого рестарта.

        Returns:
            Итоговый отчет ReloadReport.
        """
        if strategy == ReloadStrategy.NONE:
            return ReloadReport(
                strategy=ReloadStrategy.NONE,
                success=True,
                message="Файлы не требуют перезагрузки кода.",
            )

        if strategy == ReloadStrategy.HOT_SWAP:
            return self.reload_modules(files=files)

        if strategy == ReloadStrategy.GRACEFUL_RESTART:
            return self.schedule_graceful_restart(delay_sec=delay_sec)

        return ReloadReport(
            strategy=strategy,
            success=False,
            message=f"Неизвестная стратегия перезагрузки: {strategy}",
        )

    @staticmethod
    def wait_for_port(
        host: str = "127.0.0.1",
        port: int = 8080,
        timeout: float = 10.0,
    ) -> bool:
        """Ожидает освобождения TCP порта перед запуском сервера.

        Args:
            host: Хост сервера.
            port: Порт TCP.
            timeout: Таймаут в секундах.

        Returns:
            True, если порт свободен, иначе False.
        """
        return wait_for_port_free(host=host, port=port, timeout=timeout)
