"""
Модуль chutils.http.client — HttpClient и AsyncHttpClient.

Предоставляет:
- `HttpClient` — синхронный HTTP-клиент на httpx (с fallback на urllib при отсутствии httpx).
- `AsyncHttpClient` — асинхронный HTTP-клиент на httpx (требует httpx).

Оба клиента поддерживают:
- Интеграцию с `ResiliencePolicy` (retry, timeout, semaphore, circuit breaker).
- Автоматическое маскирование чувствительных заголовков в логах.
- Контекстные менеджеры (with / async with).
- JSON-тело запроса и ответа.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any, Self

from chutils.env import is_package_installed
from chutils.logger import get_logger

from .fallback import UrllibFallbackClient
from .orchestration import (
    AttemptTracker,
    build_url,
    execute_sync_attempt,
    log_request,
    log_response,
    prepare_request,
    run_with_policy_sync,
)
from .response import CaseInsensitiveHeaders, HttpResponse
from .transport import HttpxSyncTransport, is_http_transport

if TYPE_CHECKING:
    from .resilience import ResiliencePolicy

# ─── Проверка доступности httpx ──────────────────────────────────────────────

HTTPX_AVAILABLE: bool = is_package_installed("httpx")

# Lazy-импорт httpx (только если доступен)
if HTTPX_AVAILABLE:
    try:
        import httpx  # chutils: ignore[ChutilsIntegrationRule]
    except ImportError:
        httpx = None  # type: ignore[assignment]
        HTTPX_AVAILABLE = False
else:
    httpx = None  # type: ignore[assignment]

_FALLBACK_WARNING_EMITTED: bool = False
"""Флаг для единоразового предупреждения о fallback."""

# ─── Ленивый логгер ──────────────────────────────────────────────────────────

logger = get_logger(__name__)


# ─── Хелпер: конвертация httpx.Response → HttpResponse ──────────────────────


def _httpx_to_response(
    resp: object,
    *,
    fallback_elapsed: float | None = None,
) -> HttpResponse:
    """Конвертирует httpx.Response в унифицированный HttpResponse.

    Args:
        resp: Экземпляр httpx.Response.
        fallback_elapsed: Замеренное время запроса (сек.), используемое, если
            httpx не заполнил `response.elapsed` (например, при кастомном
            транспорте или MockTransport).

    Returns:
        Объект HttpResponse.
    """
    # Используем duck-typing чтобы избежать прямого импорта httpx в аннотациях
    resp_any: Any = resp
    try:
        elapsed = float(resp_any.elapsed.total_seconds())
    except (RuntimeError, AttributeError, TypeError, ValueError):
        # httpx >= 0.28: '.elapsed' недоступен до чтения/закрытия ответа,
        # а MockTransport/кастомный транспорт может его не заполнить.
        elapsed = fallback_elapsed if fallback_elapsed is not None else 0.0
    return HttpResponse(
        status_code=resp_any.status_code,
        headers=CaseInsensitiveHeaders(resp_any.headers),
        content=resp_any.content,
        elapsed=elapsed,
        url=str(resp_any.url),
    )


# ─── HttpClient ───────────────────────────────────────────────────────────────


class HttpClient:
    """Синхронный HTTP-клиент с батареями (httpx + fallback на urllib).

    При наличии `httpx` использует его как транспорт. При отсутствии —
    прозрачно переключается на встроенный `urllib.request`, выводя
    единоразовое предупреждение в лог.

    Args:
        base_url: Базовый URL-префикс для всех запросов.
        default_headers: Заголовки, добавляемые к каждому запросу.
        timeout: Таймаут запросов по умолчанию в секундах.
        policy: Политика отказоустойчивости (retry, semaphore и т.д.).
        sensitive_headers: Дополнительные заголовки для маскирования в логах.
        transport: Опциональный `HttpTransport` (протокол chutils) или
            низкоуровневый httpx-транспорт (например, `httpx.MockTransport`).

    Example:
        ```python
        from chutils.http import HttpClient, ResiliencePolicy

        policy = ResiliencePolicy(retries=3, timeout=10.0)
        with HttpClient(base_url="https://api.example.com", policy=policy) as client:
            resp = client.get("/users/1")
            resp.raise_for_status()
            data = resp.json()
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
        transport: Any = None,
    ) -> None:
        """Инициализирует HttpClient.

        Args:
            base_url: Базовый URL для всех запросов.
            default_headers: Заголовки по умолчанию для каждого запроса.
            timeout: Таймаут в секундах.
            policy: Политика отказоустойчивости.
            sensitive_headers: Имена заголовков для маскирования в логах.
            transport: Опциональный HttpTransport или низкоуровневый httpx-транспорт.
        """
        self.base_url = base_url.rstrip("/")
        self.default_headers: dict[str, str] = default_headers or {}
        self.timeout = timeout
        self.policy = policy
        self.transport: Any = transport
        self._use_custom_transport = is_http_transport(transport)
        if self._use_custom_transport:
            self._transport: Any = transport
        else:
            if transport is not None and (not HTTPX_AVAILABLE or httpx is None):
                from chutils.exceptions import OptionalDependencyError

                raise OptionalDependencyError(
                    "Низкоуровневый httpx-транспорт требует установленного httpx.",
                    dependency="httpx",
                    hint="Установите его: pip install chutils[http]",
                )
            self._transport = HttpxSyncTransport(
                base_url=self.base_url,
                default_headers=self.default_headers,
                timeout=self.timeout,
                httpx_transport=transport,
            )
        self._extra_sensitive: frozenset[str] = frozenset(
            h.lower() for h in (sensitive_headers or set())
        )
        self._fallback: UrllibFallbackClient | None = None

    @property
    def _httpx_client(self) -> Any:
        """Возвращает текущий httpx.Client транспорта.

        Returns:
            Экземпляр httpx.Client или None.
        """
        client = getattr(self._transport, "client", None)
        return client

    @_httpx_client.setter
    def _httpx_client(self, value: Any) -> None:
        """Устанавливает текущий httpx.Client транспорта.

        Args:
            value: Экземпляр httpx.Client или None.
        """
        if isinstance(self._transport, HttpxSyncTransport) or hasattr(
            self._transport, "client"
        ):
            self._transport.client = value

    def _get_fallback_client(self) -> UrllibFallbackClient:
        """Возвращает (или создаёт) fallback-клиент на urllib.

        Returns:
            Экземпляр UrllibFallbackClient.
        """
        if self._fallback is None:
            self._fallback = UrllibFallbackClient(
                base_url=self.base_url,
                default_headers=self.default_headers,
                timeout=self.timeout,
                policy=self.policy,
                sensitive_headers=set(self._extra_sensitive),
            )
        return self._fallback

    def _build_url(self, path: str) -> str:
        """Строит полный URL.

        Args:
            path: Путь или абсолютный URL.

        Returns:
            Полный URL.
        """
        return build_url(self.base_url, path)

    def _emit_fallback_warning(self) -> None:
        """Логирует предупреждение о переходе на urllib (единоразово)."""
        global _FALLBACK_WARNING_EMITTED
        if not _FALLBACK_WARNING_EMITTED:
            _FALLBACK_WARNING_EMITTED = True
            logger.warning(
                "httpx не установлен. HttpClient использует urllib fallback. "
                "Установите httpx для полной функциональности: pip install chutils[http]"
            )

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
        """Выполняет HTTP-запрос.

        Args:
            method: HTTP-метод (GET, POST, PUT, DELETE, PATCH).
            path: Путь или абсолютный URL.
            headers: Дополнительные заголовки.
            json_data: Данные для JSON-тела запроса.
            data: Сырое тело запроса (bytes или str).
            timeout: Таймаут для этого конкретного запроса.

        Returns:
            Объект HttpResponse.
        """
        if not self._use_custom_transport and (
            not HTTPX_AVAILABLE or httpx is None
        ):
            self._emit_fallback_warning()
            return self._get_fallback_client().request(
                method,
                path,
                headers=headers,
                json_data=json_data,
                data=data,
                timeout=timeout,
            )

        prepared = prepare_request(
            method,
            path,
            base_url=self.base_url,
            default_headers=self.default_headers,
            headers=headers,
            json_data=json_data,
            data=data,
            timeout=timeout,
            default_timeout=self.timeout,
        )
        log_request(logger, prepared, self._extra_sensitive)

        tracker = AttemptTracker()

        def _call() -> HttpResponse:
            return execute_sync_attempt(
                self._transport, prepared, tracker, self.policy
            )

        resp = run_with_policy_sync(self.policy, _call, tracker)

        assert isinstance(resp, HttpResponse)

        log_response(logger, prepared, resp)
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
            json_data: Данные для JSON-тела.
            data: Сырое тело.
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
            json_data: Данные для JSON-тела.
            data: Сырое тело.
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
            json_data: Данные для JSON-тела.
            data: Сырое тело.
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
        """Закрывает клиент и освобождает ресурсы."""
        close = getattr(self._transport, "close", None)
        if callable(close):
            try:
                close()
            except Exception:
                pass
        if self._fallback is not None:
            self._fallback.close()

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


# ─── AsyncHttpClient ──────────────────────────────────────────────────────────

from .async_client import AsyncHttpClient

__all__ = ["HTTPX_AVAILABLE", "AsyncHttpClient", "HttpClient", "httpx"]
