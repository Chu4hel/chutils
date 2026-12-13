"""
Сериализаторы для chutils.store.

Включает JSON, Pickle (с мерами безопасности) и Raw-сериализаторы.
"""

from __future__ import annotations

import hashlib
import hmac
import io
import json
import os
import pickle
import struct
from typing import IO, Any, ClassVar


class PickleSecurityError(Exception):
    """Ошибка безопасности при работе с PickleSerializer."""


class _RestrictedUnpickler(pickle.Unpickler):
    """Ограниченный Unpickler с allowlist для базовых типов."""

    _ALLOWED_MODULES: ClassVar[set[str]] = {
        "builtins",
        "collections",
        "datetime",
        "decimal",
        "enum",
        "functools",
        "pathlib",
        "uuid",
    }
    _ALLOWED_CLASSES: ClassVar[set[tuple[str, str]]] = {
        ("builtins", "dict"),
        ("builtins", "list"),
        ("builtins", "tuple"),
        ("builtins", "set"),
        ("builtins", "frozenset"),
        ("builtins", "str"),
        ("builtins", "bytes"),
        ("builtins", "bytearray"),
        ("builtins", "int"),
        ("builtins", "float"),
        ("builtins", "bool"),
        ("builtins", "complex"),
        ("builtins", "type"),
        ("builtins", "NoneType"),
        ("builtins", "object"),
        ("builtins", "slice"),
        ("collections", "OrderedDict"),
        ("collections", "defaultdict"),
        ("collections", "deque"),
        ("collections", "Counter"),
        ("datetime", "datetime"),
        ("datetime", "date"),
        ("datetime", "time"),
        ("datetime", "timedelta"),
        ("decimal", "Decimal"),
        ("enum", "Enum"),
        ("uuid", "UUID"),
        ("pathlib", "PosixPath"),
        ("pathlib", "WindowsPath"),
        ("pathlib", "PurePosixPath"),
        ("pathlib", "PureWindowsPath"),
    }

    def __init__(
        self,
        file: IO[bytes],
        *,
        allowed_modules: set[str] | None = None,
        allowed_classes: set[tuple[str, str]] | None = None,
    ) -> None:
        """Инициализирует ограниченный Unpickler.

        Args:
            file: Бинарный поток для чтения pickle-данных.
            allowed_modules: Дополнительные разрешенные модули.
            allowed_classes: Дополнительные разрешенные пары (модуль, имя класса).
        """
        super().__init__(file)
        self._allowed_modules = set(self._ALLOWED_MODULES)
        if allowed_modules:
            self._allowed_modules.update(allowed_modules)
        self._allowed_classes = set(self._ALLOWED_CLASSES)
        if allowed_classes:
            self._allowed_classes.update(allowed_classes)

    def find_class(self, module: str, name: str) -> Any:
        """Проверяет класс по allowlist перед десериализацией.

        Args:
            module: Имя модуля класса.
            name: Имя класса.

        Returns:
            Разрешенный объект класса.

        Raises:
            PickleSecurityError: Если класс не входит в allowlist.
        """
        if (module, name) in self._allowed_classes:
            return super().find_class(module, name)
        if module in self._allowed_modules and module == "builtins":
            return super().find_class(module, name)
        raise PickleSecurityError(
            f"Pickle десериализация заблокирована для небезопасного класса: {module}.{name}. "
            "Используйте JSON-сериализатор или добавьте класс в allowlist через PickleSerializer."
        )


class JSONSerializer:
    """Сериализатор данных в формате JSON."""

    def dumps(self, value: Any) -> str:
        """Сериализует значение в JSON-строку.

        Args:
            value: Значение для сериализации.

        Returns:
            JSON строка.
        """
        return json.dumps(value, ensure_ascii=False)

    def loads(self, raw_value: str | bytes) -> Any:
        """Десериализует JSON значение.

        Args:
            raw_value: Исходное значение JSON.

        Returns:
            Десериализованный объект.
        """
        if isinstance(raw_value, bytes):
            raw_value = raw_value.decode("utf-8")
        return json.loads(raw_value)


class PickleSerializer:
    """
    Сериализатор данных в формате Pickle с мерами безопасности.

    Безопасность:
    - Предупреждение при каждом использовании (logger)
    - Опциональная HMAC-подпись (проверка перед десериализацией)
    - RestrictedUnpickler с allowlist классов
    - Ограничение размера данных
    - Возможность отключить через переменную окружения CHUTILS_STORE_ALLOW_PICKLE=false
    """

    _WARNING_EMITTED = False

    def __init__(
        self,
        *,
        use_restricted: bool = True,
        allow_pickle: bool | None = None,
        hmac_key: str | bytes | None = None,
        hmac_algo: str = "sha256",
        max_size_bytes: int = 256 * 1024 * 1024,  # 256MB
        allowed_modules: set[str] | None = None,
        allowed_classes: set[tuple[str, str]] | None = None,
    ) -> None:
        if allow_pickle is None:
            # chutils: ignore[ChutilsIntegrationRule]
            env_val = os.environ.get("CHUTILS_STORE_ALLOW_PICKLE", "true")
            allow_pickle = env_val.lower() not in ("false", "0", "no", "off")

        if not allow_pickle:
            raise PickleSecurityError(
                "Pickle-сериализация отключена через переменную окружения CHUTILS_STORE_ALLOW_PICKLE=false. "
                "Используйте JSON-сериализатор."
            )

        self.use_restricted = use_restricted
        self.hmac_key = hmac_key
        self.hmac_algo = hmac_algo
        self.max_size_bytes = max_size_bytes
        self.allowed_modules = allowed_modules
        self.allowed_classes = allowed_classes

        self._emit_warning()

    def _emit_warning(self) -> None:
        if PickleSerializer._WARNING_EMITTED:
            return
        try:
            from chutils.logger import setup_logger

            logger = setup_logger("chutils.store.manager")
            logger.warning(
                "Используется небезопасный по умолчанию PickleSerializer. "
                "Десериализация pickle может привести к RCE при работе с недоверенными данными. "
                "Рекомендуется использовать JSON-сериализатор. "
                "Для отключения: CHUTILS_STORE_ALLOW_PICKLE=false"
            )
        except Exception:
            # chutils: ignore[ChutilsIntegrationRule]
            import logging

            logging.getLogger("chutils.store.manager").warning(
                "Используется небезопасный по умолчанию PickleSerializer. "
                "Рекомендуется использовать JSON-сериализатор."
            )
        PickleSerializer._WARNING_EMITTED = True

    def dumps(self, value: Any) -> bytes:
        """Сериализует значение в байты Pickle.

        Args:
            value: Значение для сериализации.

        Returns:
            Сериализованные байты.
        """
        data = pickle.dumps(value)
        if self.hmac_key:
            key = (
                self.hmac_key.encode("utf-8")
                if isinstance(self.hmac_key, str)
                else self.hmac_key
            )
            sig = hmac.new(
                key, data, getattr(hashlib, self.hmac_algo)
            ).digest()
            # Формат: [4 байта длина подписи][подпись][данные]
            return struct.pack(">I", len(sig)) + sig + data
        return data

    def loads(self, raw_value: str | bytes) -> Any:
        """Десериализует значение Pickle.

        Args:
            raw_value: Исходные байты или строка.

        Returns:
            Десериализованный объект.
        """
        if isinstance(raw_value, str):
            raw_value = raw_value.encode("utf-8")

        if not isinstance(raw_value, (bytes, bytearray)):
            raise PickleSecurityError(
                "PickleSerializer.loads ожидает bytes или str"
            )

        data = bytes(raw_value)

        if self.max_size_bytes and len(data) > self.max_size_bytes:
            raise PickleSecurityError(
                f"Данные pickle слишком большие: {len(data)} байт > {self.max_size_bytes} байт. "
                "Увеличьте max_size_bytes или используйте другой формат."
            )

        payload = data
        if self.hmac_key:
            if len(payload) < 4:
                raise PickleSecurityError(
                    "Некорректный формат подписанных pickle-данных"
                )
            sig_len = struct.unpack(">I", payload[:4])[0]
            if len(payload) < 4 + sig_len:
                raise PickleSecurityError(
                    "Некорректный формат подписанных pickle-данных"
                )
            sig = payload[4 : 4 + sig_len]
            payload = payload[4 + sig_len :]
            key = (
                self.hmac_key.encode("utf-8")
                if isinstance(self.hmac_key, str)
                else self.hmac_key
            )
            expected = hmac.new(
                key, payload, getattr(hashlib, self.hmac_algo)
            ).digest()
            if not hmac.compare_digest(sig, expected):
                raise PickleSecurityError(
                    "Неверная HMAC-подпись pickle-данных. Возможна подмена."
                )

        if self.use_restricted:
            fobj = io.BytesIO(payload)
            unpickler = _RestrictedUnpickler(
                fobj,
                allowed_modules=self.allowed_modules,
                allowed_classes=self.allowed_classes,
            )
            return unpickler.load()

        return pickle.loads(payload)


class RawSerializer:
    """Пасс-через сериализатор без изменений."""

    def dumps(self, value: Any) -> Any:
        """Возвращает значение без изменений.

        Args:
            value: Исходное значение.

        Returns:
            То же значение.
        """
        return value

    def loads(self, raw_value: Any) -> Any:
        """Возвращает значение без изменений.

        Args:
            raw_value: Исходное значение.

        Returns:
            То же значение.
        """
        return raw_value


def _get_serializer(serializer_type: str | Any) -> Any:
    """Фабрик�� для создания экземпляра сериализатора.

    Args:
        serializer_type: Строковый тип ('json', 'pickle', 'raw') или экземпляр с dumps/loads.

    Returns:
        Экземпляр сериализатора.
    """
    if hasattr(serializer_type, "dumps") and hasattr(serializer_type, "loads"):
        return serializer_type

    if isinstance(serializer_type, str):
        name = serializer_type.lower()
        if name == "json":
            return JSONSerializer()
        elif name == "pickle":
            return PickleSerializer()
        elif name in ("raw", "none", "passthrough"):
            return RawSerializer()

    return JSONSerializer()
