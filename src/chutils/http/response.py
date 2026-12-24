"""
Модели HTTP-ответа, регистронезависимые заголовки и общие хелперы.

Модуль не зависит от fallback-клиента и может использоваться всеми
реализациями HTTP-клиентов chutils.
"""

from __future__ import annotations

import json
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from typing import Self, cast

# ─── Сенситивные заголовки для маскирования в логах ─────────────────────────

_SENSITIVE_HEADERS: frozenset[str] = frozenset(
    {
        "authorization",
        "x-api-key",
        "api-key",
        "cookie",
        "set-cookie",
        "token",
        "x-auth-token",
        "proxy-authorization",
    }
)


def _mask_headers(
    headers: Mapping[str, str],
    extra: frozenset[str] = frozenset(),
) -> dict[str, str]:
    """Маскирует значения чувствительных заголовков для логирования.

    Args:
        headers: Словарь HTTP-заголовков.
        extra: Дополнительные имена заголовков для маскирования.

    Returns:
        Копия словаря с заменёнными значениями для сенситивных ключей.
    """
    return {
        k: "[MASKED]"
        if k.lower() in _SENSITIVE_HEADERS or k.lower() in extra
        else v
        for k, v in headers.items()
    }


# ─── CaseInsensitiveHeaders ───────────────────────────────────────────────────


class CaseInsensitiveHeaders(dict[str, str]):
    """Словарь HTTP-заголовков с регистронезависимым доступом по имени.

    Ключи сохраняют исходный регистр (как их вернул сервер), но поиск,
    проверка вхождения, изменение и удаление работают без учёта регистра:
    `headers.get("etag")` найдёт значение заголовка `ETag`.

    Example:
        ```python
        headers = CaseInsensitiveHeaders({"ETag": '"abc"'})
        headers.get("etag")  # '"abc"'
        headers["etag"]  # '"abc"'
        "ETAG" in headers  # True
        ```
    """

    def __init__(
        self,
        data: Mapping[str, str] | None = None,
        **kwargs: str,
    ) -> None:
        """Инициализирует словарь заголовков.

        Args:
            data: Исходный mapping или итерируемое пар (имя, значение).
            **kwargs: Дополнительные заголовки.
        """
        super().__init__()
        self._key_map: dict[str, str] = {}
        if data:
            self.update(data)
        if kwargs:
            self.update(kwargs)

    def __setitem__(self, key: str, value: str) -> None:
        """Устанавливает заголовок, заменяя существующий с другим регистром."""
        if not isinstance(key, str):
            raise TypeError("Ключ заголовка должен быть строкой.")
        lower = key.lower()
        existing = self._key_map.get(lower)
        if existing is not None and existing != key:
            super().__delitem__(existing)
        super().__setitem__(key, value)
        self._key_map[lower] = key

    def __getitem__(self, key: str) -> str:
        """Возвращает значение заголовка без учёта регистра."""
        if not isinstance(key, str):
            raise KeyError(key)
        actual = self._key_map.get(key.lower())
        if actual is None:
            raise KeyError(key)
        return super().__getitem__(actual)

    def __delitem__(self, key: str) -> None:
        """Удаляет заголовок без учёта регистра."""
        if not isinstance(key, str):
            raise KeyError(key)
        actual = self._key_map.pop(key.lower(), None)
        if actual is None:
            raise KeyError(key)
        super().__delitem__(actual)

    def __contains__(self, key: object) -> bool:
        """Проверяет наличие заголовка без учёта регистра."""
        if not isinstance(key, str):
            return False
        return key.lower() in self._key_map

    def get(self, key: str, default: str | None = None) -> str | None:  # type: ignore[override]
        """Возвращает значение заголовка или default, если он отсутствует.

        Args:
            key: Имя заголовка (без учёта регистра).
            default: Значение по умолчанию при отсутствии заголовка.

        Returns:
            Значение заголовка или default.
        """
        if not isinstance(key, str):
            return default
        try:
            return self[key]
        except KeyError:
            return default

    def pop(self, key: str, *default: object) -> str:
        """Удаляет и возвращает заголовок без учёта регистра.

        Args:
            key: Имя заголовка (без учёта регистра).
            *default: Значение по умолчанию при отсутствии заголовка.

        Returns:
            Значение удалённого заголовка или default.

        Raises:
            KeyError: Если заголовок отсутствует и default не передан.
        """
        if not isinstance(key, str):
            if default:
                return cast(str, default[0])
            raise KeyError(key)
        actual = self._key_map.pop(key.lower(), None)
        if actual is None:
            if default:
                return cast(str, default[0])
            raise KeyError(key)
        return super().pop(actual)

    def setdefault(self, key: str, default: str = "") -> str:
        """Возвращает существующий заголовок или устанавливает default.

        Args:
            key: Имя заголовка (без учёта регистра).
            default: Значение по умолчанию для установки.

        Returns:
            Существующее значение или default.
        """
        if not isinstance(key, str):
            raise TypeError("Ключ заголовка должен быть строкой.")
        existing = self._key_map.get(key.lower())
        if existing is not None:
            return super().__getitem__(existing)
        self[key] = default
        return default

    def update(self, data: object = (), **kwargs: str) -> None:  # type: ignore[override]
        """Обновляет словарь заголовков без учёта регистра.

        Args:
            data: Отображение или итерируемая пара ключ-значение.
            **kwargs: Дополнительные заголовки.
        """
        if isinstance(data, Mapping):
            items: Iterable[tuple[str, str]] = data.items()
        else:
            items = cast(Iterable[tuple[str, str]], data)
        for key, value in items:
            self[key] = value
        for key, value in kwargs.items():
            self[key] = value

    def clear(self) -> None:
        """Очищает заголовки и индекс ключей."""
        super().clear()
        self._key_map.clear()

    def popitem(self) -> tuple[str, str]:
        """Удаляет и возвращает произвольную пару (имя, значение).

        Returns:
            Кортеж (имя заголовка в исходном регистре, значение).

        Raises:
            KeyError: Если словарь пуст.
        """
        if not self._key_map:
            raise KeyError("popitem(): словарь заголовков пуст")
        actual, value = super().popitem()
        self._key_map.pop(actual.lower(), None)
        return actual, value

    def __ior__(self, other: object, /) -> Self:  # type: ignore[override, misc]
        """Обновляет заголовки через оператор |= с синхронизацией индекса."""
        self.update(other)
        return self

    def copy(self) -> CaseInsensitiveHeaders:
        """Возвращает копию словаря заголовков.

        Returns:
            Новый экземпляр CaseInsensitiveHeaders с копией заголовков.
        """
        return CaseInsensitiveHeaders(self)


def _extract_status_code(exc: Exception) -> int:
    """Извлекает HTTP-статус-код из исключения для retry_on_status_codes.

    Args:
        exc: Перехваченное исключение.

    Returns:
        Статус-код или 0, если код не удалось определить.
    """
    code = getattr(exc, "status_code", None)
    if isinstance(code, int):
        return code
    # ChutilsException хранит детали в .context, а не в атрибутах.
    context = getattr(exc, "context", None)
    if isinstance(context, Mapping):
        ctx_code = context.get("status_code")
        if isinstance(ctx_code, int):
            return ctx_code
    return 0


# ─── HttpResponse ─────────────────────────────────────────────────────────────


@dataclass(init=False)
class HttpResponse:
    """Ответ HTTP-запроса.

    Attributes:
        status_code: HTTP-статус-код ответа.
        headers: Заголовки ответа.
        content: Тело ответа в байтах.
        elapsed: Время выполнения запроса в секундах.
        url: Итоговый URL (с учётом редиректов).
    """

    status_code: int
    headers: CaseInsensitiveHeaders
    content: bytes
    elapsed: float
    url: str

    def __init__(
        self,
        status_code: int,
        headers: Mapping[str, str] | CaseInsensitiveHeaders,
        content: bytes,
        elapsed: float,
        url: str,
    ) -> None:
        """Инициализирует ответ, преобразуя обычный словарь заголовков.

        Args:
            status_code: HTTP-статус-код ответа.
            headers: Заголовки ответа (словарь или CaseInsensitiveHeaders).
            content: Тело ответа в байтах.
            elapsed: Время выполнения запроса в секундах.
            url: Итоговый URL.
        """
        self.status_code = status_code
        self.headers = (
            headers
            if isinstance(headers, CaseInsensitiveHeaders)
            else CaseInsensitiveHeaders(headers)
        )
        self.content = content
        self.elapsed = elapsed
        self.url = url

    @property
    def text(self) -> str:
        """Тело ответа в виде строки UTF-8.

        Returns:
            Декодированное тело ответа.
        """
        return self.content.decode("utf-8", errors="replace")

    def json(self) -> object:
        """Десериализует тело ответа как JSON.

        Returns:
            Распарсенный JSON-объект.

        Raises:
            ValueError: Если тело не является корректным JSON.
        """
        return json.loads(self.content)

    def raise_for_status(self) -> None:
        """Вызывает исключение, если статус-код указывает на ошибку (4xx / 5xx).

        Raises:
            HttpClientError: Если статус-код >= 400.
        """
        from chutils.exceptions import HttpClientError

        if self.status_code >= 400:
            raise HttpClientError(
                f"HTTP {self.status_code} для URL: {self.url}",
                status_code=self.status_code,
                url=self.url,
            )
