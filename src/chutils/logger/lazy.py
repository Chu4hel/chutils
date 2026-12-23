"""Ленивая инициализация логгеров chutils.

Модуль намеренно не импортирует ``logger.core`` (а через него — ``config`` и
``env``) на уровне модуля. Благодаря этому ``get_logger()`` можно безопасно
вызывать при импорте модулей, участвующих в инициализации конфигурации:
``setup_logger()`` будет вызван только при первом обращении к логгеру.
"""

from __future__ import annotations

# stdlib logging нужен как fallback при реентерабельном вызове во время setup_logger
import logging  # chutils: ignore[ChutilsIntegrationRule]
import threading
from typing import TYPE_CHECKING, Any, cast

if TYPE_CHECKING:
    from .core import ChutilsLogger

_INTERNAL_ATTRS = frozenset({"_name", "_kwargs", "_logger", "_lock"})
_init_state = threading.local()
"""Потоколокальное состояние инициализации логгера (защита от рекурсии)."""


class LazyLogger:
    """Прокси логгера, откладывающий вызов ``setup_logger()`` до первого обращения.

    Экземпляр создаётся функцией :func:`get_logger` и не выполняет настройку
    логирования при создании. Любое обращение к атрибуту (например,
    ``logger.info(...)``) лениво вызывает ``setup_logger()`` и делегирует вызов
    полученному ``ChutilsLogger``.

    Args:
        name: Имя логгера, передаваемое в ``setup_logger()``.
        **kwargs: Дополнительные аргументы ``setup_logger()``.
    """

    def __init__(self, name: str = "app_logger", **kwargs: Any) -> None:
        object.__setattr__(self, "_name", name)
        object.__setattr__(self, "_kwargs", kwargs)
        object.__setattr__(self, "_logger", None)
        object.__setattr__(self, "_lock", threading.RLock())

    @property
    def name(self) -> str:
        """Имя логгера без его инициализации.

        Returns:
            Имя, переданное в ``get_logger()``.
        """
        return cast(str, object.__getattribute__(self, "_name"))

    def _resolve(self) -> ChutilsLogger:
        """Возвращает реальный логгер, при необходимости вызывая setup_logger.

        Returns:
            Настроенный экземпляр ``ChutilsLogger``.
        """
        logger = object.__getattribute__(self, "_logger")
        if logger is not None:
            return cast("ChutilsLogger", logger)

        if getattr(_init_state, "initializing", False):
            # setup_logger() читает конфиг и может сам логировать через этот же
            # прокси. Возвращаем неконфигурированный stdlib-логгер, чтобы не
            # уйти в бесконечную рекурсию повторных вызовов setup_logger().
            return cast("ChutilsLogger", logging.getLogger(self._name))

        lock = object.__getattribute__(self, "_lock")
        with lock:
            logger = object.__getattribute__(self, "_logger")
            if logger is None:
                from .core import setup_logger

                name = object.__getattribute__(self, "_name")
                kwargs = object.__getattribute__(self, "_kwargs")
                _init_state.initializing = True
                try:
                    logger = setup_logger(name, **kwargs)
                finally:
                    _init_state.initializing = False
                object.__setattr__(self, "_logger", logger)
        return cast("ChutilsLogger", logger)

    def __getattr__(self, item: str) -> Any:
        """Делегирует обращение к атрибуту реальному логгеру.

        Args:
            item: Имя атрибута.

        Returns:
            Значение атрибута реального логгера.

        Raises:
            AttributeError: Для служебных dunder-атрибутов без инициализации.
        """
        if item.startswith("__") and item.endswith("__"):
            raise AttributeError(item)
        return getattr(self._resolve(), item)

    def __setattr__(self, item: str, value: Any) -> None:
        """Устанавливает атрибут на прокси или на реальном логгере.

        Args:
            item: Имя атрибута.
            value: Значение атрибута.
        """
        if item in _INTERNAL_ATTRS:
            object.__setattr__(self, item, value)
            return
        setattr(self._resolve(), item, value)

    def __repr__(self) -> str:
        """Возвращает отладочное представление прокси.

        Returns:
            Строка с именем логгера и состоянием инициализации.
        """
        state = "initialized" if object.__getattribute__(self, "_logger") is not None else "lazy"
        name = object.__getattribute__(self, "_name")
        return f"<LazyLogger name={name!r} state={state}>"


def get_logger(name: str = "app_logger", **kwargs: Any) -> ChutilsLogger:
    """Возвращает ленивый логгер chutils.

    В отличие от :func:`chutils.logger.setup_logger`, не настраивает логирование
    сразу: ``setup_logger()`` вызывается при первом обращении к логгеру. Это
    позволяет безопасно использовать ``get_logger(__name__)`` на уровне модуля,
    в том числе в ``chutils.config`` и ``chutils.env``, которые участвуют в
    цепочке импорта ``logger.core``.

    Args:
        name: Имя логгера. По умолчанию ``"app_logger"``.
        **kwargs: Дополнительные аргументы, передаваемые в ``setup_logger()``.

    Returns:
        Ленивый прокси, ведущий себя как ``ChutilsLogger`` после первого обращения.

    Example:
        ```python
        from chutils.logger import get_logger

        logger = get_logger(__name__)  # setup_logger ещё не вызван
        logger.info("Сообщение")  # здесь произойдёт инициализация
        ```
    """
    return cast("ChutilsLogger", LazyLogger(name, **kwargs))
