"""Сервис горячей подмены модулей в ОЗУ (In-Memory Hot-Swap) и обновления DI-контейнера."""

import importlib
import inspect
import sys
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any
from unittest.mock import NonCallableMock

from chutils import setup_logger
from chutils.reloader.models import ReloadReport, ReloadStrategy
from chutils.reloader.resolver import ModuleDependencyResolver

logger = setup_logger("chutils.reloader.swapper")

__all__ = ["InMemorySnapshot", "InMemorySwapper"]

_MOCK_RESERVED_ATTRS: frozenset[str] = frozenset(
    {
        "method_calls",
        "mock_calls",
        "call_args",
        "call_args_list",
        "call_count",
        "called",
        "return_value",
        "side_effect",
    }
)


@dataclass
class InMemorySnapshot:
    """Поверхностный снимок состояния модулей и сервисов DI-контейнера в ОЗУ.

    Используется для транзакционного автоматического отката при сбое перезагрузки
    и для ручного возврата к последней стабильной версии без закрытия браузера.
    """

    module_dicts: dict[str, dict[str, Any]] = field(default_factory=dict)
    container_attrs: dict[str, Any] = field(default_factory=dict)
    instance_states: list[tuple[Any, type[Any], dict[str, Any]]] = field(
        default_factory=list
    )
    custom_state: dict[str, Any] = field(default_factory=dict)


class InMemorySwapper:
    """Оркестрирует горячую замену модулей в ОЗУ без закрытия приложения."""

    def __init__(
        self,
        resolver: ModuleDependencyResolver,
        container_getter: Callable[[], object] | None = None,
        critical_modules: list[tuple[str, str, str]] | None = None,
        rebind_hook: Callable[[object, dict[str, object], list[str]], list[str]]
        | None = None,
        migration_hook: Callable[[object, list[str]], int] | None = None,
        health_check_hook: Callable[[object | None, list[str]], bool] | None = None,
    ) -> None:
        """Инициализирует сервис горячей подмены модулей.

        Args:
            resolver: Резолвер путей и топологии модулей.
            container_getter: Опциональная функция для получения активного DI-контейнера.
            critical_modules: Приоритетный список кортежей (module_name, class_name, container_attr).
            rebind_hook: Опциональный хук для пользовательской перепривязки сервисов в контейнере.
            migration_hook: Опциональный хук для миграции моделей данных в памяти.
            health_check_hook: Опциональный хук пост-проверки целостности после перезагрузки.
        """
        self.resolver = resolver
        self.container_getter = container_getter
        self.critical_modules = critical_modules or []
        self.rebind_hook = rebind_hook
        self.migration_hook = migration_hook
        self.health_check_hook = health_check_hook
        self._last_stable_snapshot: InMemorySnapshot | None = None

    @property
    def can_rollback(self) -> bool:
        """Показывает, доступен ли сохраненный стабильный снимок в ОЗУ для отката.

        Returns:
            True, если есть снимок для возврата, иначе False.
        """
        return self._last_stable_snapshot is not None

    @property
    def last_stable_snapshot(self) -> InMemorySnapshot | None:
        """Возвращает последний стабильный снимок состояния в ОЗУ.

        Returns:
            Экземпляр InMemorySnapshot или None.
        """
        return self._last_stable_snapshot

    def capture_custom_state(self, container: object | None) -> dict[str, Any]:
        """Захватывает дополнительное пользовательское состояние контейнера перед Hot-Swap.

        Может переопределяться в наследниках (например, для сохранения очереди задач).

        Args:
            container: Экземпляр DI-контейнера или None.

        Returns:
            Словарь с пользовательским состоянием для возможного отката.
        """
        return {}

    def restore_custom_state(
        self, container: object | None, custom_state: dict[str, Any]
    ) -> None:
        """Восстанавливает дополнительное пользовательское состояние контейнера при откате.

        Args:
            container: Экземпляр DI-контейнера или None.
            custom_state: Словарь состояния, ранее полученный из capture_custom_state.
        """

    def capture_snapshot(
        self, ordered_modules: list[str], container: object | None
    ) -> InMemorySnapshot:
        """Создает поверхностный снимок модулей sys.modules и сервисов DI-контейнера.

        Args:
            ordered_modules: Список имен модулей, запланированных к перезагрузке.
            container: Экземпляр DI-контейнера или None.

        Returns:
            Сформированный снимок InMemorySnapshot.
        """
        snapshot = InMemorySnapshot()

        all_mod_names = set(ordered_modules) | {
            mod for mod, _, _ in self.critical_modules if mod
        }
        for mod_name in all_mod_names:
            mod = sys.modules.get(mod_name)
            if mod is not None and hasattr(mod, "__dict__"):
                snapshot.module_dicts[mod_name] = dict(mod.__dict__)

        if container is not None:
            all_services = self.discover_container_services(container)
            attr_names: set[str] = {attr for _, _, attr in all_services if attr} | {
                attr for _, _, attr in self.critical_modules if attr
            }

            container_dict = getattr(container, "__dict__", {})
            if isinstance(container_dict, dict):
                for key in container_dict:
                    if (
                        isinstance(key, str)
                        and not key.startswith("_")
                        and key not in _MOCK_RESERVED_ATTRS
                    ):
                        attr_names.add(key)

            seen_instance_ids: set[int] = set()
            for attr_name in attr_names:
                if attr_name in _MOCK_RESERVED_ATTRS:
                    continue
                try:
                    if (
                        hasattr(container, "__dict__")
                        and isinstance(container, NonCallableMock)
                        and attr_name not in container.__dict__
                    ):
                        continue
                    val = getattr(container, attr_name, None)
                except Exception as err:
                    logger.debug(f"Пропуск атрибута {attr_name}: {err}")
                    continue

                if val is None or inspect.isfunction(val) or inspect.ismethod(val):
                    continue

                snapshot.container_attrs[attr_name] = val
                inst_id = id(val)
                if inst_id not in seen_instance_ids:
                    seen_instance_ids.add(inst_id)
                    if not isinstance(val, NonCallableMock) and hasattr(
                        val, "__dict__"
                    ):
                        try:
                            snapshot.instance_states.append(
                                (val, val.__class__, dict(val.__dict__))
                            )
                        except Exception as e:
                            logger.debug(
                                f"Не удалось сохранить __dict__ для {attr_name}: {e}"
                            )

            try:
                snapshot.custom_state = self.capture_custom_state(container)
            except Exception as e:
                logger.debug(f"Не удалось захватить custom_state: {e}")

        return snapshot

    def restore_snapshot(
        self, snapshot: InMemorySnapshot, container: object | None = None
    ) -> tuple[list[str], list[str]]:
        """Восстанавливает состояние модулей и сервисов контейнера из снимка в ОЗУ.

        Args:
            snapshot: Снимок InMemorySnapshot для восстановления.
            container: Опциональный экземпляр DI-контейнера.

        Returns:
            Кортеж (список_восстановленных_модулей, список_восстановленных_сервисов).
        """
        restored_modules: list[str] = []
        restored_services: list[str] = []

        for mod_name, saved_dict in snapshot.module_dicts.items():
            mod = sys.modules.get(mod_name)
            if mod is not None and hasattr(mod, "__dict__"):
                try:
                    mod.__dict__.clear()
                    mod.__dict__.update(saved_dict)
                    restored_modules.append(mod_name)
                except Exception as e:
                    logger.warning(
                        f"Ошибка при восстановлении __dict__ модуля {mod_name}: {e}"
                    )

        target_container = (
            container
            if container is not None
            else (self.container_getter() if self.container_getter else None)
        )
        if target_container is not None:
            for inst, orig_cls, orig_dict in snapshot.instance_states:
                try:
                    inst.__class__ = orig_cls
                except Exception as e:
                    logger.debug(f"Не удалось откатить __class__ для {inst}: {e}")
                try:
                    inst.__dict__.clear()
                    inst.__dict__.update(orig_dict)
                except Exception as e:
                    logger.debug(f"Не удалось откатить __dict__ для {inst}: {e}")

            for attr_name, orig_val in snapshot.container_attrs.items():
                try:
                    setattr(target_container, attr_name, orig_val)
                    restored_services.append(attr_name)
                except Exception as e:
                    logger.warning(
                        f"Не удалось восстановить сервис {attr_name} в контейнере: {e}"
                    )

            try:
                self.restore_custom_state(target_container, snapshot.custom_state)
            except Exception as e:
                logger.warning(f"Ошибка при восстановлении custom_state: {e}")

        return restored_modules, restored_services

    def rollback_hot_swap(self) -> ReloadReport:
        """Вручную откатывает последнюю горячую перезагрузку к стабильному снимку в ОЗУ.

        Returns:
            Отчет ReloadReport с результатами восстановления состояния в памяти.
        """
        if self._last_stable_snapshot is None:
            msg = (
                "Откат невозможен: отсутствует сохраненный стабильный снимок в памяти."
            )
            logger.warning(msg)
            return ReloadReport(
                strategy=ReloadStrategy.HOT_SWAP,
                reloaded_modules=[],
                rebound_services=[],
                restart_scheduled=False,
                success=False,
                rolled_back=False,
                message=msg,
            )

        snapshot = self._last_stable_snapshot
        self._last_stable_snapshot = None
        container = self.container_getter() if self.container_getter else None
        restored_mods, restored_svcs = self.restore_snapshot(snapshot, container)

        msg = (
            f"Откат Hot-Swap выполнен: восстановлено {len(restored_mods)} модулей "
            f"и {len(restored_svcs)} сервисов в памяти."
        )
        logger.info(msg)
        return ReloadReport(
            strategy=ReloadStrategy.HOT_SWAP,
            reloaded_modules=restored_mods,
            rebound_services=restored_svcs,
            restart_scheduled=False,
            success=True,
            rolled_back=True,
            message=msg,
        )

    def discover_container_services(
        self, container: object
    ) -> list[tuple[str, str, str]]:
        """Динамически обнаруживает сервисы в контейнере зависимостей.

        Args:
            container: Экземпляр DI-контейнера.

        Returns:
            Список кортежей (имя_модуля, имя_класса, имя_атрибута_в_контейнере).
        """
        discovered: list[tuple[str, str, str]] = list(self.critical_modules)
        known_attrs = {attr for _, _, attr in discovered if attr}

        # Обходим все атрибуты контейнера
        for attr_name in dir(container):
            if attr_name.startswith("_") or attr_name in known_attrs:
                continue
            try:
                val = getattr(container, attr_name)
                if val is None or inspect.isfunction(val) or inspect.ismethod(val):
                    continue
                cls = getattr(val, "__class__", None)
                if not cls:
                    continue
                mod_name = getattr(cls, "__module__", "")
                if self.resolver.app_prefixes:
                    if any(
                        mod_name.startswith(pfx) for pfx in self.resolver.app_prefixes
                    ):
                        discovered.append((mod_name, cls.__name__, attr_name))
                        known_attrs.add(attr_name)
                else:
                    discovered.append((mod_name, cls.__name__, attr_name))
                    known_attrs.add(attr_name)
            except Exception as e:
                logger.debug(f"Пропуск атрибута {attr_name} при обнаружении: {e}")

        return discovered

    def upgrade_live_instance(self, instance: object, new_cls: type[Any]) -> None:
        """Обновляет класс экземпляра и доинициализирует новые атрибуты из сигнатуры __init__.

        Args:
            instance: Живой объект в ОЗУ.
            new_cls: Обновленный класс после importlib.reload.
        """
        try:
            instance.__class__ = new_cls
        except Exception as e:
            logger.debug(f"Не удалось обновить __class__ для {instance}: {e}")

        # Инспектируем сигнатуру __init__ для доинициализации новых атрибутов со значениями по умолчанию
        try:
            init_sig = inspect.signature(new_cls.__init__)
            for p_name, param in init_sig.parameters.items():
                if p_name in ("self", "args", "kwargs"):
                    continue
                if (
                    param.default != inspect.Parameter.empty
                    and p_name not in instance.__dict__
                ):
                    instance.__dict__[p_name] = param.default
                    logger.debug(
                        f"Инициализирован новый атрибут {p_name}={param.default} в {new_cls.__name__}"
                    )
        except Exception as e:
            logger.debug(f"Инспекция __init__ для {new_cls.__name__} не удалась: {e}")

    def apply_hot_swap(self, files: list[Path | str] | None = None) -> ReloadReport:
        """Выполняет горячую замену модулей в ОЗУ с транзакционным All-or-Nothing откатом.

        Args:
            files: Опциональный список конкретных измененных файлов (если None — перезагружаются критичные модули).

        Returns:
            Отчет ReloadReport с перечнем перезагруженных модулей и сервисов либо информацией об откате.
        """
        reloaded_modules: list[str] = []
        rebound_services: list[str] = []

        # 1. Формирование списка модулей с учетом каскада зависимостей
        target_mod_names: set[str] = set()
        if files:
            for f in files:
                mod = self.resolver.file_to_module_name(f)
                if mod:
                    target_mod_names.add(mod)
        else:
            target_mod_names = {mod for mod, _, _ in self.critical_modules if mod}

        # Каскад зависимых модулей для корректного обновления импортов
        ordered_modules = self.resolver.resolve_dependent_modules(target_mod_names)

        container = self.container_getter() if self.container_getter else None

        # Создаем снимок для транзакционной безопасности и возможности ручного/авто отката
        snapshot = self.capture_snapshot(ordered_modules, container)

        failed_stage: str | None = None
        failed_module: str | None = None
        error_msg: str | None = None

        try:
            # 2. Выполнение importlib.reload() с транзакционным контролем
            for mod_name in ordered_modules:
                if mod_name in sys.modules:
                    try:
                        importlib.reload(sys.modules[mod_name])
                        reloaded_modules.append(mod_name)
                        logger.info(f"Модуль {mod_name} успешно перезагружен в памяти.")
                    except Exception as e:
                        failed_stage = "importlib.reload"
                        failed_module = mod_name
                        error_msg = f"Ошибка перезагрузки модуля {mod_name}: {e}"
                        logger.error(error_msg)
                        raise

            # 3. Универсальный In-Memory Rebind сервисов контейнера зависимостей
            if container:
                all_services = self.discover_container_services(container)
                created_instances: dict[str, Any] = {}

                for mod_name, class_name, attr_name in all_services:
                    if not class_name or not attr_name:
                        continue

                    # Если модуль не перезагружался, пропускаем
                    if mod_name not in reloaded_modules and files:
                        continue

                    loaded_mod = sys.modules.get(mod_name)
                    if not loaded_mod:
                        continue

                    new_cls = getattr(loaded_mod, class_name, None)
                    if not new_cls:
                        continue

                    existing_svc = getattr(container, attr_name, None)
                    if existing_svc is not None:
                        # Обновляем __class__ и доинициализируем новые поля конструктора
                        self.upgrade_live_instance(existing_svc, new_cls)
                        if attr_name not in rebound_services:
                            rebound_services.append(attr_name)

                # Вызов пользовательского хука перепривязки (например, для создания воркеров с активной сессией)
                if self.rebind_hook is not None:
                    try:
                        hook_rebound = self.rebind_hook(
                            container, created_instances, reloaded_modules
                        )
                        if hook_rebound:
                            for svc_name in hook_rebound:
                                if svc_name not in rebound_services:
                                    rebound_services.append(svc_name)
                    except Exception as e:
                        failed_stage = "rebind_hook"
                        failed_module = None
                        error_msg = f"Ошибка в rebind_hook: {e}"
                        logger.error(error_msg)
                        raise

                # Вызов хука миграции живых структур данных в памяти
                if self.migration_hook is not None:
                    try:
                        migrated_count = self.migration_hook(
                            container, reloaded_modules
                        )
                        if migrated_count > 0:
                            logger.info(
                                f"Мигрировано {migrated_count} структур данных в памяти."
                            )
                    except Exception as e:
                        failed_stage = "migration_hook"
                        failed_module = None
                        error_msg = f"Ошибка в migration_hook: {e}"
                        logger.error(error_msg)
                        raise

            # 4. Проверка здоровья (Health Check Hook)
            if self.health_check_hook is not None:
                try:
                    is_healthy = self.health_check_hook(container, reloaded_modules)
                    if not is_healthy:
                        failed_stage = "health_check_hook"
                        failed_module = None
                        error_msg = (
                            "Health check hook вернул статус неисправности (False)"
                        )
                        logger.error(error_msg)
                        raise RuntimeError(error_msg)
                except Exception as e:
                    if not failed_stage:
                        failed_stage = "health_check_hook"
                        error_msg = f"Исключение в health_check_hook: {e}"
                        logger.error(error_msg)
                    raise

        except Exception as exc:
            # Транзакционный All-or-Nothing автоматический откат к снимку
            logger.warning(
                f"Сбой перезагрузки на этапе {failed_stage or 'unknown'}. "
                f"Запуск автоматического отката модулей и контейнера в ОЗУ..."
            )
            restored_mods, restored_svcs = self.restore_snapshot(snapshot, container)
            total_err = error_msg or str(exc)
            rollback_msg = (
                f"Hot-Swap отменен из-за ошибки ({total_err}). "
                f"Выполнен авто-откат в памяти: восстановлено {len(restored_mods)} модулей, "
                f"{len(restored_svcs)} сервисов."
            )
            logger.info(rollback_msg)
            return ReloadReport(
                strategy=ReloadStrategy.HOT_SWAP,
                reloaded_modules=reloaded_modules,
                rebound_services=rebound_services,
                restart_scheduled=False,
                success=False,
                rolled_back=True,
                failed_module=failed_module or failed_stage,
                error=total_err,
                message=rollback_msg,
            )

        # Перезагрузка и валидация успешно завершены -> сохраняем снимок как стабильный для ручного отката
        self._last_stable_snapshot = snapshot

        msg = (
            f"Hot-Swap завершен: перезагружено {len(reloaded_modules)} модулей, "
            f"обновлено {len(rebound_services)} сервисов в памяти."
        )
        logger.info(msg)
        return ReloadReport(
            strategy=ReloadStrategy.HOT_SWAP,
            reloaded_modules=reloaded_modules,
            rebound_services=rebound_services,
            restart_scheduled=False,
            success=True,
            rolled_back=False,
            message=msg,
        )
