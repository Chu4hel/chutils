"""
Ядро системы конфигурации.

Обеспечивает оркестрацию загрузки из разных источников (основной файл,
специфичный для окружения, локальный, переменные окружения), валидацию
Pydantic-моделью и сохранение значений.

Детали загрузки вынесены в `config.loader`, переопределения окружения и
Pydantic-алиасы — в `config.env_overrides`, сохранение — в `config.persistence`.
"""

from __future__ import annotations

import asyncio
import concurrent.futures.thread  # noqa: F401
import functools
from typing import TYPE_CHECKING, Any, TypeVar

from chutils.exceptions import OptionalDependencyError
from chutils.logger import get_logger
from chutils.typing import JSONDict

from . import utils
from .env_overrides import enrich_config_data_with_pydantic_aliases
from .loader import load_config_data
from .manager import _cm
from .persistence import persist_config_value
from .providers import get_providers

if TYPE_CHECKING:
    from pydantic import BaseModel

T = TypeVar("T", bound="BaseModel")
"""Тип для Pydantic моделей."""

logger = get_logger(__name__)

_PROVIDERS = get_providers(utils._nest_ini_dict)
"""Реестр провайдеров (использует _nest_ini_dict из utils)."""

_config_plugins_loaded = False


def _ensure_config_plugins_loaded() -> None:
    """Лениво загружает плагины конфигурации и добавляет их в _PROVIDERS."""
    global _config_plugins_loaded
    if not _config_plugins_loaded:
        _config_plugins_loaded = True
        try:
            from ..plugins import ConfigProviderPlugin, registry

            registry.discover_plugins("chutils.plugins.config")
            external_providers = registry.get_plugins_by_type(ConfigProviderPlugin)
            for provider in external_providers:
                extensions = []
                if hasattr(provider, "supported_extensions"):
                    extensions = provider.supported_extensions
                else:
                    ext = provider.name
                    if not ext.startswith("."):
                        ext = f".{ext}"
                    extensions = [ext]

                for ext in extensions:
                    ext_lower = ext.lower()
                    if ext_lower not in _PROVIDERS:
                        _PROVIDERS[ext_lower] = provider
                        logger.debug(
                            "Зарегистрирован внешний ConfigProvider для расширения %s",
                            ext_lower,
                        )
        except Exception as e:
            logger.error("Ошибка при загрузке плагинов конфигурации: %s", str(e))


def get_config(
    model: type[T] | None = None,
    remote_url: str | None = None,
    remote_auth: tuple[str, str] | None = None,
    polling_interval: int | None = None,
    sse_url: str | None = None,
    sse_headers: dict[str, str] | None = None,
) -> JSONDict | T:
    """
    Загружает и объединяет конфигурацию из всех доступных источников.

    Результат кэшируется. Повторные вызовы возвращают кэшированный объект,
    если он не был сброшен (например, при сохранении нового значения).

    Порядок применения конфигураций (от меньшего приоритета к большему):
    1. Основной файл (config.yml)
    2. Файл окружения (config.{CH_ENV}.yml)
    3. Локальный файл (config.local.yml)
    4. Удаленный источник (если указан remote_url)
    5. Переменные окружения (CH_SECTION_KEY)

    Args:
        model: Опциональный класс Pydantic модели для валидации.
        remote_url: URL для загрузки удаленной конфигурации.
        remote_auth: Кортеж (login, password) для Basic Auth.
        polling_interval: Интервал опроса удаленного источника в секундах.
            Если не указан, опрос не запускается.
        sse_url: URL для подключения к SSE-серверу событий об обновлениях.
        sse_headers: HTTP-заголовки для подключений к SSE-серверу.

    Returns:
       Словарь со всей конфигурацией проекта или экземпляр Pydantic модели.
       Если файлы не найдены, возвращается пустой словарь (или ошибка валидации модели).

    Raises:
        ConfigLoadError: Если произошла ошибка при чтении файлов конфигурации.
        ConfigParseError: Если файлы конфигурации содержат синтаксические ошибки.
        OptionalDependencyError: Если передана `model`, но пакет `pydantic` не установлен.
    """

    def _do_load() -> JSONDict:
        # Гарантируем инициализацию путей
        if not _cm.paths_initialized:
            _cm.initialize_paths(utils.find_project_root)

        _cm.acquire_file_lock()
        try:
            config_data = load_config_data(
                model=model,
                providers=_PROVIDERS,
                ensure_plugins_loaded=_ensure_config_plugins_loaded,
                remote_url=remote_url,
                remote_auth=remote_auth,
                polling_interval=polling_interval,
                sse_url=sse_url,
                sse_headers=sse_headers,
                logger=logger,
            )

            # Записываем переменные окружения в трассировку
            if _cm.tracing_enabled:
                _cm.trace_env_vars()

            return config_data
        finally:
            _cm.release_file_lock()

    config_data = _cm.load_config_safe(_do_load)

    if model is not None:
        from chutils.env import has_pydantic

        if not has_pydantic():
            raise OptionalDependencyError(
                "Pydantic is required for configuration validation.",
                dependency="pydantic",
                hint="Install it with 'pip install chutils[pydantic]' or 'poetry add pydantic'.",
            )
        enrich_config_data_with_pydantic_aliases(config_data, model)
        return model(**config_data)

    return config_data


_config_async_lock: asyncio.Lock | None = None


def _get_config_async_lock() -> asyncio.Lock:
    global _config_async_lock
    if _config_async_lock is None:
        _config_async_lock = asyncio.Lock()
    return _config_async_lock


async def aget_config(model: type[T] | None = None) -> JSONDict | T:
    """
    Асинхронная версия get_config.

    Args:
        model: Опциональный класс Pydantic модели для валидации.

    Returns:
        Словарь конфигурации или экземпляр Pydantic модели.
    """
    async with _get_config_async_lock():
        loop = asyncio.get_running_loop()
        return await loop.run_in_executor(
            None, functools.partial(get_config, model=model)
        )


def save_config_value(
    section: str,
    key: str,
    value: Any,
    cfg_file: str | None = None,
    save_to_local: bool = False,
    notify: bool = True,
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
        save_to_local: Если True, и существует локальный файл конфигурации
            (например, `config.local.yml`), значение будет сохранено в него.
            По умолчанию False.
        notify: Если True (по умолчанию), Hot-Reload watcher уведомит о
            смене конфигурации. Если False, уведомление будет подавлено.

    Returns:
        True: Если значение было успешно обновлено и сохранено.
        False: Если файл не найден, или произошла ошибка.
    """
    return persist_config_value(
        section,
        key,
        value,
        cfg_file=cfg_file,
        save_to_local=save_to_local,
        notify=notify,
        providers=_PROVIDERS,
        ensure_plugins_loaded=_ensure_config_plugins_loaded,
        logger=logger,
    )


async def asave_config_value(
    section: str,
    key: str,
    value: Any,
    cfg_file: str | None = None,
    save_to_local: bool = False,
    notify: bool = True,
) -> bool:
    """
    Асинхронно сохраняет одно значение в конфигурационном файле.
    Работает как асинхронная обертка вокруг синхронной `save_config_value()`.

    Args:
        section: Имя секции.
        key: Имя ключа в секции.
        value: Новое значение для ключа.
        cfg_file: Опциональный путь к файлу для сохранения. Если указан,
            имеет приоритет над `save_to_local`.
        save_to_local: Если True, и существует локальный файл конфигурации
            (например, `config.local.yml`), значение будет сохранено в него.
            По умолчанию False.
        notify: Если True (по умолчанию), Hot-Reload watcher уведомит о
            смене конфигурации. Если False, уведомление будет подавлено.

    Returns:
        True: Если значение было успешно обновлено и сохранено.
        False: Если файл не найден, или произошла ошибка.
    """
    async with _get_config_async_lock():
        loop = asyncio.get_running_loop()
        return await loop.run_in_executor(
            None,
            functools.partial(
                save_config_value, section, key, value, cfg_file, save_to_local, notify
            ),
        )
