"""
Общие утилиты ленивой загрузки атрибутов модулей.

Модуль не импортирует тяжёлые подсистемы chutils, чтобы не создавать
циклических зависимостей и побочных эффектов при импорте пакетов.
"""

from __future__ import annotations

import importlib
import importlib.util
from collections.abc import Iterable, Mapping
from typing import Any


def resolve_lazy_attr(
    mapping: Mapping[str, tuple[str, str | None]],
    name: str,
    package: str,
    *,
    allow_submodule: bool = False,
) -> Any:
    """Загружает ленивый атрибут модуля по карте отображения.

    Args:
        mapping: Карта имён атрибутов в пары (путь к модулю, имя атрибута).
        name: Имя запрашиваемого атрибута.
        package: Полное имя пакета для относительных импортов.
        allow_submodule: Разрешать импорт субмодуля, отсутствующего в карте.

    Returns:
        Загруженный атрибут или модуль.

    Raises:
        AttributeError: Если атрибут отсутствует в карте и не является субмодулем.
    """
    if name in mapping:
        module_path, attr_name = mapping[name]
        module = importlib.import_module(module_path, package)
        if attr_name is None:
            return module
        return getattr(module, attr_name)

    if allow_submodule:
        try:
            spec = importlib.util.find_spec(f".{name}", package)
            if spec is not None:
                return importlib.import_module(f".{name}", package)
        except Exception:
            pass

    raise AttributeError(f"module {package!r} has no attribute {name!r}")


def lazy_dir(mapping: Mapping[str, Any], extra: Iterable[str] = ()) -> list[str]:
    """Формирует отсортированный список имён для функции __dir__.

    Args:
        mapping: Карта ленивых атрибутов модуля.
        extra: Дополнительные имена, которые нужно включить в результат.

    Returns:
        Отсортированный список уникальных имён.
    """
    return sorted(set(mapping.keys()) | set(extra))
