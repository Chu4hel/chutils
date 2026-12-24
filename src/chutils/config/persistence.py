"""
Сохранение значений конфигурации в файл через выбранный провайдер.

Модуль выделен из config.core и отвечает за выбор целевого файла, вызов
провайдера сохранения и сброс кэша конфигурации.
"""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from typing import Any

from . import utils
from .manager import _cm


def persist_config_value(
    section: str,
    key: str,
    value: Any,
    cfg_file: str | None = None,
    save_to_local: bool = False,
    notify: bool = True,
    *,
    providers: dict[str, Any],
    ensure_plugins_loaded: Callable[[], None],
    logger: Any,
) -> bool:
    """
    Сохраняет или обновляет одно значение в файле конфигурации.

    Warning:
        Важно: При сохранении в `.yml` комментарии и форматирование будут утеряны.
        При сохранении в `.ini` - сохраняются.

    Args:
        section: Имя секции.
        key: Имя ключа в секции.
        value: Новое значение для ключа.
        cfg_file: Опциональный путь к файлу для сохранения. Если указан,
            имеет приоритет над `save_to_local`.
        save_to_local: Если True, и существует локальный файл конфигурации,
            значение будет сохранено в него.
        notify: Если True, Hot-Reload watcher уведомит о смене конфигурации.
        providers: Реестр провайдеров сохранения по расширению файла.
        ensure_plugins_loaded: Колбэк ленивой загрузки плагинов провайдеров.
        logger: Логгер для сообщений о сохранении.

    Returns:
        True, если значение было успешно обновлено и сохранено; иначе False.
    """
    # Гарантируем инициализацию путей
    if not _cm.paths_initialized:
        _cm.initialize_paths(utils.find_project_root)

    path: str | None = None

    # Явный путь в cfg_file имеет высший приоритет
    if cfg_file:
        path = cfg_file
    else:
        main_path, _, local_path = _cm.get_all_config_paths()
        if save_to_local and local_path:
            path = local_path
            logger.debug("Для сохранения выбран локальный файл конфигурации: %s", path)
        else:
            path = main_path

    if path is None:
        logger.error(
            "Невозможно сохранить значение: путь к файлу конфигурации не определен."
        )
        return False

    if not notify:
        # Фиксируем время внутреннего сохранения для подавления Hot-Reload
        _cm.mark_internal_save()
    ext = Path(path).suffix.lower()
    ensure_plugins_loaded()
    provider = providers.get(ext)

    if not provider:
        logger.warning("Сохранение для формата %s не поддерживается.", ext)
        return False

    _cm.acquire_file_lock()
    try:
        success = provider.save(path, section, key, value)
        if success:
            logger.debug(
                "Ключ '%s' в секции '[%s]' обновлен в файле %s", key, section, path
            )
            # Сбрасываем кэш
            _cm.clear_cache()
            return True
    finally:
        _cm.release_file_lock()

    return False
