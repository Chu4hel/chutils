"""
Загрузка и объединение конфигурации из файлов, удалённых источников и окружения.

Модуль выделен из config.core и отвечает за последовательную загрузку основного,
окруженческого и локального файлов, удалённого HTTP-провайдера, SSE-клиента и
применение переопределений из переменных окружения.
"""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from typing import Any

from chutils.typing import JSONDict

from . import utils
from .env_overrides import apply_env_overrides
from .manager import _cm
from .providers import HttpConfigProvider


def load_config_data(
    *,
    model: type[Any] | None,
    providers: dict[str, Any],
    ensure_plugins_loaded: Callable[[], None],
    remote_url: str | None = None,
    remote_auth: tuple[str, str] | None = None,
    polling_interval: int | None = None,
    sse_url: str | None = None,
    sse_headers: dict[str, str] | None = None,
    logger: Any,
) -> JSONDict:
    """Загружает и объединяет конфигурацию из всех источников.

    Порядок применения конфигураций (от меньшего приоритета к большему):
    1. Основной файл.
    2. Файл окружения.
    3. Локальный файл.
    4. Удалённый источник.
    5. Переменные окружения.

    Args:
        model: Опциональная Pydantic-модель для сопоставления алиасов.
        providers: Реестр провайдеров форматов файлов.
        ensure_plugins_loaded: Колбэк ленивой загрузки плагинов провайдеров.
        remote_url: URL удалённого источника конфигурации.
        remote_auth: Кортеж (login, password) для Basic Auth.
        polling_interval: Интервал опроса удалённого источника в секундах.
        sse_url: URL SSE-сервера событий об обновлениях.
        sse_headers: HTTP-заголовки для подключения к SSE-серверу.
        logger: Логгер для сообщений о загрузке.

    Returns:
        Объединённый словарь конфигурации.
    """
    main_path, env_path, local_path = _cm.get_all_config_paths()
    config_data: JSONDict = {}

    def load_from_path(path: str) -> JSONDict:
        ext = Path(path).suffix.lower()
        ensure_plugins_loaded()
        provider = providers.get(ext)
        if provider:
            data: JSONDict = provider.load(path)
            logger.debug("Конфигурация загружена из %s (%s)", path, ext)
            return data
        logger.warning("Неподдерживаемый формат файла конфигурации: %s", path)
        return {}

    # Последовательно загружаем и объединяем файлы в порядке приоритета
    if main_path and Path(main_path).exists():
        data = load_from_path(main_path)
        _cm.record_trace_dict(data, main_path)
        utils.deep_merge(config_data, data)
    else:
        logger.debug("Основной файл конфигурации не найден или не указан.")

    if env_path and Path(env_path).exists():
        data = load_from_path(env_path)
        _cm.record_trace_dict(data, env_path)
        utils.deep_merge(config_data, data)
    else:
        logger.debug("Конфигурационный файл окружения не найден.")

    if local_path and Path(local_path).exists():
        data = load_from_path(local_path)
        _cm.record_trace_dict(data, local_path)
        utils.deep_merge(config_data, data)
    else:
        logger.debug("Локальный файл конфигурации не найден или не указан.")

    # 4. Удаленный источник (HttpConfigProvider)
    if remote_url:
        username, password = remote_auth if remote_auth else (None, None)
        if not _cm.remote_provider or _cm.remote_provider.url != remote_url:
            # Останавливаем старый опрос, если был
            if _cm.remote_provider:
                _cm.remote_provider.stop_polling()

            provider = HttpConfigProvider(
                url=remote_url,
                username=username,
                password=password,
                nest_func=utils._nest_ini_dict,
            )
            _cm.remote_provider = provider

            if polling_interval:
                provider.start_polling(interval=polling_interval)

        try:
            remote_data = _cm.remote_provider.load()
            _cm.record_trace_dict(remote_data, remote_url)
            utils.deep_merge(config_data, remote_data)
        except Exception as e:
            logger.error(
                "Ошибка загрузки удаленной конфигурации с %s: %s", remote_url, e
            )

    if sse_url and (not _cm.sse_client or _cm.sse_client.url != sse_url):
        if _cm.sse_client:
            _cm.sse_client.stop()
        from .sse import SseConfigClient

        sse_client = SseConfigClient(
            url=sse_url,
            headers=sse_headers,
            on_reload=_cm.trigger_reload,
        )
        _cm.sse_client = sse_client
        sse_client.start()

    # 5. Переменные окружения (CH_SECTION_KEY / CH_SECTION__KEY)
    apply_env_overrides(config_data, model)
    return config_data
