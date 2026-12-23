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

import importlib.util
import time
from typing import TYPE_CHECKING, Any, Self

from .fallback import (
    _SENSITIVE_HEADERS,
    CaseInsensitiveHeaders,
    HttpResponse,
    UrllibFallbackClient,
    _extract_status_code,
)

if TYPE_CHECKING:
    from chutils.logger import ChutilsLogger

    from .resilience import ResiliencePolicy

# ─── Проверка доступности httpx ──────────────────────────────────────────────

HTTPX_AVAILABLE: bool = importlib.util.find_spec("httpx") is not None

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

_module_logger: ChutilsLogger | None = None


def _get_log() -> ChutilsLogger:
    """Возвращает лениво инициализированный логгер модуля.

    Returns:
        Экземпляр ChutilsLogger.
    """
    global _module_logger
    if _module_logger is None:
        from chutils import logger as chutils_logger

        _module_logger = chutils_logger.setup_logger(__name__)
    if _module_logger is None:
        raise RuntimeError("Не удалось инициализировать логгер chutils.http.client")
    return _module_logger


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


def _mask_headers(headers: dict[str, str], extra: frozenset[str]) -> dict[str, str]:
    """Маскирует чувствительные заголовки для логирования.

    Args:
        headers: Исходный словарь заголовков.
        extra: Дополнительные имена заголовков для маскирования.

    Returns:
        Копия словаря с заменёнными значениями.
    """
    return {
        k: "[MASKED]" if k.lower() in _SENSITIVE_HEADERS or k.lower() in extra else v
        for k, v in headers.items()
    }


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
        transport: Опциональный httpx-транспорт (например, `httpx.MockTransport`
            или `httpx.HTTPTransport`), передаваемый создаваемым httpx-клиентам.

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
            transport: Опциональный httpx-транспорт (например, MockTransport).
        """
        self.base_url = base_url.rstrip("/")
        self.default_headers: dict[str, str] = default_headers or {}
        self.timeout = timeout
        self.policy = policy
        self.transport: Any = transport
        self._extra_sensitive: frozenset[str] = frozenset(
            h.lower() for h in (sensitive_headers or set())
        )
        self._fallback: UrllibFallbackClient | None = None
        self._httpx_client: Any = None  # httpx.Client instance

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
        if path.startswith(("http://", "https://")):
            return path
        return self.base_url + "/" + path.lstrip("/") if self.base_url else path

    def _emit_fallback_warning(self) -> None:
        """Логирует предупреждение о переходе на urllib (единоразово)."""
        global _FALLBACK_WARNING_EMITTED
        if not _FALLBACK_WARNING_EMITTED:
            _FALLBACK_WARNING_EMITTED = True
            _get_log().warning(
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
        if not HTTPX_AVAILABLE or httpx is None:
            self._emit_fallback_warning()
            return self._get_fallback_client().request(
                method,
                path,
                headers=headers,
                json_data=json_data,
                data=data,
                timeout=timeout,
            )

        url = self._build_url(path)
        effective_timeout = timeout if timeout is not None else self.timeout
        merged_headers = {**self.default_headers, **(headers or {})}

        _get_log().debug(
            "→ %s %s  headers=%s",
            method.upper(),
            url,
            _mask_headers(merged_headers, self._extra_sensitive),
        )

        last_response: HttpResponse | None = None

        def _call() -> HttpResponse:
            nonlocal last_response
            assert httpx is not None
            started = time.perf_counter()
            if self._httpx_client is not None:
                raw = self._httpx_client.request(
                    method.upper(),
                    url,
                    headers=merged_headers,
                    json=json_data,
                    content=data
                    if isinstance(data, bytes)
                    else (data.encode() if data else None),
                    timeout=effective_timeout,
                )
            else:
                with httpx.Client(
                    timeout=effective_timeout, transport=self.transport
                ) as hx:
                    raw = hx.request(
                        method.upper(),
                        url,
                        headers=merged_headers,
                        json=json_data,
                        content=data
                        if isinstance(data, bytes)
                        else (data.encode() if data else None),
                    )
            response = _httpx_to_response(
                raw, fallback_elapsed=time.perf_counter() - started
            )
            last_response = response
            if (
                self.policy is not None
                and response.status_code in self.policy.retry_on_status_codes
            ):
                from chutils.exceptions import HttpClientError

                raise HttpClientError(
                    f"HTTP {response.status_code} для URL: {response.url}",
                    status_code=response.status_code,
                    url=response.url,
                )
            return response

        if self.policy is not None:
            try:
                resp = self.policy.apply_sync(
                    _call, http_error_extractor=_extract_status_code
                )
            except Exception as exc:
                if (
                    last_response is not None
                    and _extract_status_code(exc) == last_response.status_code
                ):
                    # Ретраи исчерпаны — возвращаем последний HTTP-ответ,
                    # статус проверяет пользователь через raise_for_status().
                    resp = last_response
                else:
                    raise
        else:
            resp = _call()

        assert isinstance(resp, HttpResponse)

        _get_log().debug(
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
        if self._httpx_client is not None:
            try:
                self._httpx_client.close()
            except Exception:
                pass
            self._httpx_client = None
        if self._fallback is not None:
            self._fallback.close()

    def __enter__(self) -> Self:
        """Поддержка контекстного менеджера.

        Returns:
            Сам экземпляр клиента.
        """
        if (
            self._httpx_client is None
            and HTTPX_AVAILABLE
            and httpx is not None
        ):
            self._httpx_client = httpx.Client(
                base_url=self.base_url,
                headers=self.default_headers,
                timeout=self.timeout,
                transport=self.transport,
            )
        return self

    def __exit__(self, *args: object) -> None:
        """Закрывает клиент при выходе из контекстного менеджера."""
        self.close()


# ─── AsyncHttpClient ──────────────────────────────────────────────────────────

from .async_client import AsyncHttpClient

__all__ = ["HTTPX_AVAILABLE", "AsyncHttpClient", "HttpClient", "httpx"]
