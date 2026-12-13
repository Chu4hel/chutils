"""Резолвер модулей и анализатор графа зависимостей для Hot-Reload."""

import sys
from collections.abc import Callable
from pathlib import Path

from chutils import setup_logger
from chutils.reloader.models import ReloadStrategy

logger = setup_logger("chutils.reloader.resolver")

__all__ = ["ModuleDependencyResolver"]

DEFAULT_SKIP_PATTERNS: tuple[str, ...] = (
    "data/",
    "browser_data/",
    ".agent_inbox/",
    ".agent_outbox/",
    ".issues/",
    "tests/",
    "logs/",
)

DEFAULT_RESTART_MARKERS: tuple[str, ...] = (
    "/ui/",
    "/cli.py",
    "/container.py",
    "ui/",
    "cli.py",
    "container.py",
)


def default_tier_priority(m: str) -> int:
    """Определяет стандартный архитектурный приоритет перезагрузки модулей.

    Сначала доменные модели (tier 1), затем инфраструктура (tier 2),
    затем уровень приложения (tier 3), и в конце презентационный слой/UI (tier 4).

    Args:
        m: Полное имя модуля.

    Returns:
        Целочисленный уровень приоритета (меньше — перезагружается раньше).
    """
    if "domain" in m:
        return 1
    if "infrastructure" in m:
        return 2
    if "application" in m:
        return 3
    if "ui" in m:
        return 4
    return 5


class ModuleDependencyResolver:
    """Сервис преобразования путей в имена Python-модулей и анализа топологии зависимостей."""

    def __init__(
        self,
        root_dir: Path | str = ".",
        app_prefixes: tuple[str, ...] | None = None,
        restart_markers: tuple[str, ...] | None = None,
        skip_patterns: tuple[str, ...] | None = None,
        tier_priority_func: Callable[[str], int] | None = None,
    ) -> None:
        """Инициализирует резолвер зависимостей.

        Args:
            root_dir: Корневой каталог проекта для расчета относительных путей.
            app_prefixes: Префиксы модулей приложения для фильтрации sys.modules (напр., ('my_app.',)).
            restart_markers: Маркеры путей к файлам, требующим полного рестарта процесса.
            skip_patterns: Подстроки путей к файлам, изменения которых не требуют перезагрузки.
            tier_priority_func: Пользовательская функция приоритета модулей при топологической сортировке.
        """
        self.root_dir = Path(root_dir).resolve()
        self.app_prefixes = app_prefixes
        self.restart_markers = (
            restart_markers if restart_markers is not None else DEFAULT_RESTART_MARKERS
        )
        self.skip_patterns = (
            skip_patterns if skip_patterns is not None else DEFAULT_SKIP_PATTERNS
        )
        self.tier_priority_func = tier_priority_func or default_tier_priority

    def file_to_module_name(self, file_path: Path | str) -> str | None:
        """Преобразует путь к исходному файлу Python в имя импортируемого модуля.

        Args:
            file_path: Относительный или абсолютный путь к файлу.

        Returns:
            Имя модуля (например, 'my_app.infrastructure.selectors') или None.
        """
        p = Path(file_path)
        try:
            rel = p.resolve().relative_to(self.root_dir)
        except Exception:
            rel = p

        parts = list(rel.parts)
        if not parts:
            return None

        # Убираем префикс src/, если путь начинается с него
        if parts[0] == "src":
            parts = parts[1:]

        if not parts:
            return None

        # Проверяем, что это .py файл
        last_part = parts[-1]
        if not last_part.endswith(".py"):
            return None

        parts[-1] = last_part[:-3]
        if parts[-1] == "__init__":
            parts = parts[:-1]

        if not parts:
            return None

        return ".".join(parts)

    def classify_files(self, files: list[Path | str]) -> ReloadStrategy:
        """Определяет необходимую стратегию перезагрузки на основе списка затронутых файлов.

        Args:
            files: Список путей к измененным файлам.

        Returns:
            ReloadStrategy (HOT_SWAP, GRACEFUL_RESTART или NONE).
        """
        if not files:
            return ReloadStrategy.NONE

        has_ui_or_core_change = False
        has_python_or_prompt_change = False

        for f in files:
            p_str = str(f).replace("\\", "/").lower()

            # Файлы данных, логов и очередей не требуют перезагрузки
            if any(skip in p_str for skip in self.skip_patterns):
                continue

            # Изменения UI, CLI или DI-контейнера требуют мягкого перезапуска процесса
            if any(marker.lower() in p_str for marker in self.restart_markers):
                has_ui_or_core_change = True
                continue

            # Изменения кода или промптов
            if p_str.endswith(".py") or "prompts/" in p_str:
                has_python_or_prompt_change = True

        if has_ui_or_core_change:
            return ReloadStrategy.GRACEFUL_RESTART
        if has_python_or_prompt_change:
            return ReloadStrategy.HOT_SWAP
        return ReloadStrategy.NONE

    def resolve_dependent_modules(self, target_modules: set[str]) -> list[str]:
        """Определяет каскад зависимых модулей для корректного обновления прямых импортов.

        Args:
            target_modules: Набор исходно измененных модулей.

        Returns:
            Упорядоченный список модулей для перезагрузки в топологическом порядке.
        """
        all_targets = set(target_modules)

        # Сканируем sys.modules на наличие прямых ссылок на классы из target_modules
        for mod_name, mod in list(sys.modules.items()):
            if not mod or mod_name in all_targets:
                continue

            if self.app_prefixes and not any(
                mod_name.startswith(pfx) for pfx in self.app_prefixes
            ):
                continue

            try:
                mod_dict = getattr(mod, "__dict__", {})
                for val in mod_dict.values():
                    val_cls = getattr(val, "__class__", None)
                    val_mod = getattr(val, "__module__", "") or getattr(
                        val_cls, "__module__", ""
                    )
                    if val_mod in target_modules:
                        all_targets.add(mod_name)
                        break
            except Exception as e:
                logger.debug(f"Ошибка проверки зависимостей для {mod_name}: {e}")

        return sorted(all_targets, key=lambda m: (self.tier_priority_func(m), m))
