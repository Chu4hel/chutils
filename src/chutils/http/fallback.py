"""
Fallback HTTP-клиент на базе стандартной библиотеки urllib.request.

Используется когда httpx не установлен. Поддерживает:
- GET, POST, PUT, DELETE, PATCH запросы
- Кастомные заголовки
- Таймауты
- Передачу тела запроса (JSON / bytes / str)
- Базовую обработку ошибок (HTTP-статус-коды)
- Интеграцию с ResiliencePolicy
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Self

from chutils.logger import get_logger

from .orchestration import (
    AttemptTracker,
    build_url,
    merge_headers,
    raise_for_retry_status,
    run_with_policy_sync,
)
from .response import (
    _SENSITIVE_HEADERS,
    CaseInsensitiveHeaders,
    HttpResponse,
    _extract_status_code,  # noqa: F401  # реэкспорт для обратной совместимости
    _mask_headers,
)
from .transport import HttpTransport
from .urllib_transport import UrllibTransport

if TYPE_CHECKING:
    from .resilience import ResiliencePolicy

logger = get_logger(__name__)

__all__ = [
    "CaseInsensitiveHeaders",
    "HttpResponse",
    "UrllibFallbackClient",
]


class UrllibFallbackClient:
    """Синхронный HTTP-клиент на базе urllib.request.

    Используется как fallback, когда httpx не доступен. Поддерживает
    интеграцию с `ResiliencePolicy` для retry, timeout и semaphore.

    Args:
        base_url: Базовый URL, который будет префиксом для всех запросов.
        default_headers: Заголовки по умолчанию для всех запросов.
        timeout: Таймаут подключения и чтения в секундах.
        policy: Политика отказоустойчивости.
        sensitive_headers: Дополнительные заголовки для маскирования в логах.

    Example:
        ```python
        client = UrllibFallbackClient(
            base_url="https://api.example.com",
            default_headers={"Authorization": "Bearer token"},
            timeout=10.0,
        )
        response = client.get("/users/1")
        response.raise_for_status()
        data = response.json()
        ```
    """

    def __init__(
        self,
        *,
        base_url: str = "",
        default_headers: dict[str, str] | None = None,
        timeout: float | None = 30.0,
        policy: ResiliencePolicy | None = None,
        sensitive_headers: set[str] | None = None,
        transport: HttpTransport | None = None,
    ) -> None:
        """Инициализирует fallback HTTP-клиент.

        Args:
            base_url: Базовый URL для всех запросов.
            default_headers: Заголовки, добавляемые к каждому запросу.
            timeout: Таймаут в секундах (подключение + чтение).
            policy: Политика отказоустойчивости (retry, semaphore и т.д.).
            sensitive_headers: Дополнительные имена заголовков для маскирования.
            transport: Опциональный синхронный транспорт (по умолчанию urllib).
        """
        self.base_url = base_url.rstrip("/")
        self.default_headers: dict[str, str] = default_headers or {}
        self.timeout = timeout
        self.policy = policy
        self._extra_sensitive: frozenset[str] = frozenset(
            h.lower() for h in (sensitive_headers or set())
        )
        self._transport: HttpTransport = transport or UrllibTransport()

    def _is_sensitive(self, header_name: str) -> bool:
        """Проверяет, является ли заголовок чувствительным.

        Args:
            header_name: Имя заголовка.

        Returns:
            True, если заголовок должен быть замаскирован в логах.
        """
        lower = header_name.lower()
        return lower in _SENSITIVE_HEADERS or lower in self._extra_sensitive

    def _mask(self, headers: dict[str, str]) -> dict[str, str]:
        """Маскирует чувствительные заголовки для логирования.

        Args:
            headers: Исходный словарь заголовков.

        Returns:
            Копия словаря с заменёнными значениями.
        """
        return _mask_headers(headers, self._extra_sensitive)

    def _build_url(self, path: str) -> str:
        """Строит полный URL из base_url и пути.

        Args:
            path: Путь запроса (может быть абсолютным URL).

        Returns:
            Полный URL.
        """
        return build_url(self.base_url, path)

    def request(
        self,
        method: str,
        path: str,
        *,
        headers: dict[str, str] | None = None,
        json_data: object | None = None,
        data: bytes | str | None = None,
        timeout: float | None = None,
    ) -> HttpResponse:
        """Выполняет HTTP-запрос с заданным методом.

        Args:
            method: HTTP-метод (GET, POST, PUT, DELETE, PATCH).
            path: Путь или абсолютный URL.
            headers: Дополнительные заголовки запроса.
            json_data: Данные для сериализации в JSON-тело запроса.
            data: Сырое тело запроса (bytes или str).
            timeout: Таймаут для этого конкретного запроса.

        Returns:
            Объект HttpResponse.

        Raises:
            HttpClientError: При сетевой ошибке.
            ValueError: Если переданы одновременно json_data и data.
        """
        if json_data is not None and data is not None:
            raise ValueError("Нельзя передавать json_data и data одновременно.")

        url = self._build_url(path)
        effective_timeout = timeout if timeout is not None else self.timeout

        merged_headers = merge_headers(self.default_headers, headers)
        log_headers = dict(merged_headers)
        if json_data is not None:
            log_headers.setdefault("Content-Type", "application/json")

        logger.debug(
            "→ %s %s  headers=%s",
            method.upper(),
            url,
            self._mask(log_headers),
        )

        tracker = AttemptTracker()

        def _call() -> HttpResponse:
            response = self._transport.request(
                method.upper(),
                url,
                headers=merged_headers,
                json_data=json_data,
                data=data,
                timeout=effective_timeout,
            )
            tracker.record(response)
            raise_for_retry_status(response, self.policy)
            return response

        resp = run_with_policy_sync(self.policy, _call, tracker)

        assert isinstance(resp, HttpResponse)

        logger.debug(
            "← %s %s  status=%d  elapsed=%.3fs",
            method.upper(),
            url,
            resp.status_code,
            resp.elapsed,
        )
        return resp

    def get(
        self,
        path: str,
        *,
        headers: dict[str, str] | None = None,
        timeout: float | None = None,
    ) -> HttpResponse:
        """Выполняет GET-запрос.

        Args:
            path: Путь или абсолютный URL.
            headers: Дополнительные заголовки.
            timeout: Таймаут запроса.

        Returns:
            Объект HttpResponse.
        """
        return self.request("GET", path, headers=headers, timeout=timeout)

    def post(
        self,
        path: str,
        *,
        headers: dict[str, str] | None = None,
        json_data: object | None = None,
        data: bytes | str | None = None,
        timeout: float | None = None,
    ) -> HttpResponse:
        """Выполняет POST-запрос.

        Args:
            path: Путь или абсолютный URL.
            headers: Дополнительные заголовки.
            json_data: Данные для JSON-тела запроса.
            data: Сырое тело запроса.
            timeout: Таймаут запроса.

        Returns:
            Объект HttpResponse.
        """
        return self.request(
            "POST",
            path,
            headers=headers,
            json_data=json_data,
            data=data,
            timeout=timeout,
        )

    def put(
        self,
        path: str,
        *,
        headers: dict[str, str] | None = None,
        json_data: object | None = None,
        data: bytes | str | None = None,
        timeout: float | None = None,
    ) -> HttpResponse:
        """Выполняет PUT-запрос.

        Args:
            path: Путь или абсолютный URL.
            headers: Дополнительные заголовки.
            json_data: Данные для JSON-тела запроса.
            data: Сырое тело запроса.
            timeout: Таймаут запроса.

        Returns:
            Объект HttpResponse.
        """
        return self.request(
            "PUT",
            path,
            headers=headers,
            json_data=json_data,
            data=data,
            timeout=timeout,
        )

    def delete(
        self,
        path: str,
        *,
        headers: dict[str, str] | None = None,
        timeout: float | None = None,
    ) -> HttpResponse:
        """Выполняет DELETE-запрос.

        Args:
            path: Путь или абсолютный URL.
            headers: Дополнительные заголовки.
            timeout: Таймаут запроса.

        Returns:
            Объект HttpResponse.
        """
        return self.request("DELETE", path, headers=headers, timeout=timeout)

    def patch(
        self,
        path: str,
        *,
        headers: dict[str, str] | None = None,
        json_data: object | None = None,
        data: bytes | str | None = None,
        timeout: float | None = None,
    ) -> HttpResponse:
        """Выполняет PATCH-запрос.

        Args:
            path: Путь или абсолютный URL.
            headers: Дополнительные заголовки.
            json_data: Данные для JSON-тела запроса.
            data: Сырое тело запроса.
            timeout: Таймаут запроса.

        Returns:
            Объект HttpResponse.
        """
        return self.request(
            "PATCH",
            path,
            headers=headers,
            json_data=json_data,
            data=data,
            timeout=timeout,
        )

    def close(self) -> None:
        """Закрывает транспорт клиента и освобождает ресурсы."""
        close = getattr(self._transport, "close", None)
        if callable(close):
            close()

    def __enter__(self) -> Self:
        """Поддержка контекстного менеджера.

        Returns:
            Сам экземпляр клиента.
        """
        enter = getattr(self._transport, "__enter__", None)
        if callable(enter):
            enter()
        return self

    def __exit__(self, *args: object) -> None:
        """Закрывает клиент при выходе из контекстного менеджера."""
        self.close()
