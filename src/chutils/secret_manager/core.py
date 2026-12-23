from __future__ import annotations

import asyncio
import concurrent.futures.thread  # noqa: F401
from typing import TYPE_CHECKING

from chutils.exceptions import SecretError
from chutils.typing import SecretProviderProtocol

from .. import config
from .providers import DotEnvProvider, EnvProvider, KeyringProvider

if TYPE_CHECKING:
    from ..logger import ChutilsLogger

_module_logger: ChutilsLogger | None = None
"""Экземпляр логгера, лениво инициализируемый для нужд менеджера секретов."""

_keyring_missing_warned = False
"""Флаг-предохранитель, предотвращающий повторный вывод предупреждения об отсутствии пакета keyring."""


def _warn_about_missing_keyring() -> None:
    """
    Выводит предупреждение о том, что keyring не установлен (один раз за сессию).
    """
    global _keyring_missing_warned
    if _keyring_missing_warned:
        return

    from .providers import KEYRING_AVAILABLE

    if KEYRING_AVAILABLE:
        _keyring_missing_warned = True
        return

    # Если пользователь СОВСЕМ выключил keyring, предупреждение не нужно
    if config.get_config_boolean("secrets", "disable_keyring", fallback=False):
        _keyring_missing_warned = True
        return

    # Отдельный флаг для скрытия предупреждения
    if config.get_config_boolean("secrets", "disable_keyring_warning", fallback=False):
        _keyring_missing_warned = True
        return

    import os

    # chutils: ignore[ChutilsIntegrationRule] -- фолбек на переменную окружения для отключения варнинга
    val = os.environ.get("CH_DISABLE_KEYRING_WARNING", "")
    if val.lower() in (
        "true",
        "1",
        "yes",
    ):
        _keyring_missing_warned = True
        return

    _get_logger().warning(
        "Опциональная зависимость 'keyring' не установлена. Хранилище секретов Keyring не будет доступно. "
        "Для использования системного хранилища установите пакет: pip install 'chutils[secrets]'. "
        "Вы можете скрыть это предупреждение, установив переменную окружения CH_DISABLE_KEYRING_WARNING=true "
        "или параметр secrets.disable_keyring_warning: true в конфигурации."
    )
    _keyring_missing_warned = True


def _get_logger() -> ChutilsLogger:
    """
    Получает лениво инициализированный логгер модуля.
    """
    global _module_logger
    if _module_logger is None:
        from .. import logger as chutils_logger

        _module_logger = chutils_logger.setup_logger(__name__)

    return _module_logger


class SecretManager:
    """
    Универсальный менеджер для управления секретами через цепочку провайдеров.

    Позволяет получать, сохранять и удалять секреты, используя различные стратегии
    (Keyring, .env, переменные окружения и т.д.).
    """

    prefix: str = "Chutils_"

    def __init__(
        self,
        service_name: str | None = None,
        prefix: str | None = None,
        auto_mask_logs: bool = True,
        providers: list[SecretProviderProtocol] | None = None,
    ) -> None:
        """
        Инициализирует менеджер секретов.

        Args:
            service_name: Уникальное имя сервиса. Если не указано, определяется автоматически.
            prefix: Префикс для имени сервиса (по умолчанию "Chutils_").
            auto_mask_logs: Если True, полученные секреты будут маскироваться в логах.
            providers: Список провайдеров. Если None, создается стандартная цепочка.

        Raises:
            SecretError: Если не удалось автоматически определить `service_name`.
        """
        _warn_about_missing_keyring()
        self.auto_mask_logs = auto_mask_logs

        # Определение service_name (логика сохранена для обратной совместимости)
        final_service_name = service_name
        if not final_service_name:
            final_service_name = config.get_config_value("Secrets", "service_name")

        if not final_service_name:
            final_service_name = config.get_base_dir()
            _get_logger().debug(
                "service_name для SecretManager не указан. "
                "Используется путь к проекту: '%s'",
                final_service_name,
            )

        final_prefix = prefix
        if final_prefix is None:
            final_prefix = config.get_config_value(
                "Secrets", "prefix", fallback=self.prefix
            )

        if not final_service_name:
            raise SecretError(
                "Не удалось автоматически определить 'service_name' для менеджера секретов.",
                hint="Укажите 'service_name' явно при создании SecretManager или в секции [Secrets] файла конфигурации.",
            )

        self.service_name: str = final_prefix + final_service_name

        # Инициализация провайдеров
        if providers is not None:
            self.providers = providers
        else:
            disable_keyring = config.get_config_boolean(
                "secrets", "disable_keyring", fallback=False
            )
            from .providers import KEYRING_AVAILABLE

            self.providers = []
            if KEYRING_AVAILABLE:
                self.providers.append(KeyringProvider(disable_keyring=disable_keyring))
            self.providers.extend([DotEnvProvider(), EnvProvider()])

        _get_logger().devdebug(
            "SecretManager инициализирован. Сервис: '%s', Провайдеров: %d",
            self.service_name,
            len(self.providers),
        )

    def add_provider(
        self, provider: SecretProviderProtocol, index: int | None = None
    ) -> None:
        """
        Добавляет новый провайдер в цепочку.

        Args:
            provider: Экземпляр провайдера.
            index: Позиция в списке. Если None, добавляется в конец.
        """
        if index is None:
            self.providers.append(provider)
        else:
            self.providers.insert(index, provider)

    def _ensure_plugins_loaded(self) -> None:
        """Лениво подтягивает плагины из PluginRegistry и добавляет их в providers."""
        if not hasattr(self, "_plugins_loaded"):
            self._plugins_loaded = True
            try:
                from ..plugins import SecretProviderPlugin, registry

                registry.discover_plugins("chutils.plugins.secret")
                external_providers = registry.get_plugins_by_type(SecretProviderPlugin)
                for provider in reversed(external_providers):
                    if provider not in self.providers:
                        self.providers.insert(0, provider)
            except Exception as e:
                _get_logger().error("Ошибка при загрузке плагинов секретов: %s", str(e))

    def get_secret(
        self, key: str, fallback: str | None = None, required: bool = False
    ) -> str | None:
        """Получает секрет, опрашивая провайдеры по порядку.

        Args:
            key: Имя запрашиваемого секрета.
            fallback: Значение по умолчанию, если секрет не найден.
            required: Флаг обязательности. Если True, выбрасывает исключение SecretNotFoundError при отсутствии.

        Returns:
            Значение секрета или fallback.
        """
        self._ensure_plugins_loaded()
        for provider in self.providers:
            value = provider.get(key, self.service_name)
            if value is not None:
                if self.auto_mask_logs:
                    _get_logger().add_mask(value)
                return value

        _get_logger().devdebug("Секрет '%s' не найден ни в одном из провайдеров.", key)
        if required:
            from chutils.exceptions import SecretNotFoundError

            raise SecretNotFoundError(
                f"Secret '{key}' not found in the service '{self.service_name}'"
            )
        return fallback

    def save_secret(self, key: str, value: str) -> bool:
        """Сохраняет секрет в первом провайдере, поддерживающем запись.

        Args:
            key: Имя секрета.
            value: Значение секрета.

        Returns:
            True, если сохранение успешно, иначе False.
        """
        self._ensure_plugins_loaded()
        for provider in self.providers:
            if provider.set(key, value, self.service_name):
                return True
        return False

    def delete_secret(self, key: str) -> bool:
        """Удаляет секрет во всех провайдерах, поддерживающих удаление.

        Args:
            key: Имя удаляемого секрета.

        Returns:
            True, если секрет был успешно удален хотя бы из одного провайдера, иначе False.
        """
        self._ensure_plugins_loaded()
        success = False
        for provider in self.providers:
            if provider.delete(key, self.service_name):
                success = True
        return success

    def update_secret(self, key: str, value: str) -> bool:
        """Обновляет секрет (псевдоним для save_secret).

        Args:
            key: Имя секрета.
            value: Новое значение секрета.

        Returns:
            True, если обновление успешно, иначе False.
        """
        return self.save_secret(key, value)

    # Асинхронные обертки
    async def aget_secret(
        self, key: str, fallback: str | None = None, required: bool = False
    ) -> str | None:
        """Асинхронно получает секрет.

        Args:
            key: Имя секрета.
            fallback: Значение по умолчанию.
            required: Флаг обязательности.

        Returns:
            Значение секрета или fallback.
        """
        return await asyncio.to_thread(self.get_secret, key, fallback, required)

    async def asave_secret(self, key: str, value: str) -> bool:
        """Асинхронно сохраняет секрет.

        Args:
            key: Имя секрета.
            value: Значение секрета.

        Returns:
            True при успехе, иначе False.
        """
        return await asyncio.to_thread(self.save_secret, key, value)

    async def adelete_secret(self, key: str) -> bool:
        """Асинхронно удаляет секрет.

        Args:
            key: Имя удаляемого секрета.

        Returns:
            True при успехе, иначе False.
        """
        return await asyncio.to_thread(self.delete_secret, key)
