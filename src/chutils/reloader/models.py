"""Модели данных для подсистемы горячей перезагрузки."""

from enum import Enum

from pydantic import BaseModel, Field

__all__ = [
    "ReloadReport",
    "ReloadStrategy",
]


class ReloadStrategy(str, Enum):
    """Стратегия перезагрузки кода приложения после модификации или самоисцеления."""

    NONE = "none"  # Перезагрузка не требуется
    HOT_SWAP = "hot_swap"  # In-memory горячая подмена модулей и классов в памяти
    GRACEFUL_RESTART = "graceful_restart"  # Управляемый отложенный перезапуск процесса


class ReloadReport(BaseModel):
    """Отчет о выполнении горячей перезагрузки или перезапуска."""

    strategy: ReloadStrategy = Field(
        default=ReloadStrategy.NONE,
        description="Примененная стратегия перезагрузки",
    )
    reloaded_modules: list[str] = Field(
        default_factory=list,
        description="Имена модулей Python, перезагруженных в памяти",
    )
    rebound_services: list[str] = Field(
        default_factory=list,
        description="Имена сервисов в контейнере, ссылки на которые были обновлены",
    )
    restart_scheduled: bool = Field(
        default=False,
        description="Флаг запланированного перезапуска всего процесса",
    )
    success: bool = Field(
        default=True,
        description="Успешность операции перезагрузки",
    )
    message: str = Field(
        default="",
        description="Информационное сообщение о результатах перезагрузки",
    )
    rolled_back: bool = Field(
        default=False,
        description="Флаг выполненного отката к предыдущему стабильному снимку в ОЗУ",
    )
    failed_module: str | None = Field(
        default=None,
        description="Имя модуля или этапа, на котором произошел сбой перезагрузки",
    )
    error: str | None = Field(
        default=None,
        description="Текст ошибки, вызвавшей сбой или автоматический откат",
    )
