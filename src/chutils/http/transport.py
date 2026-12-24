"""
Транспортный контракт HTTP-клиентов и встроенные реализации на базе httpx.

Новый транспорт достаточно реализовать по протоколу HttpTransport или
AsyncHttpTransport и передать его в параметр transport соответствующего клиента.
"""

from __future__ import annotations

import inspect
import time
from typing import Any, Protocol, Self, runtime_checkable
from urllib.parse import urljoin

from .orchestration import (
    encode_request_content,
    is_same_origin,
    merge_headers,
    validate_request_body,
)
from .response import CaseInsensitiveHeaders, HttpResponse

_REDIRECT_STATUS_CODES = frozenset({301, 302, 303, 307, 308})
_MAX_REDIRECTS = 20
_SENSITIVE_REDIRECT_HEADERS = frozenset(
    {"authorization", "proxy-authorization", "cookie"}
)


def _resolve_url_for_origin_check(
    httpx_module: Any, base_url: str, url: str, client: Any
) -> str:
    """Определяет URL фактической отправки по правилам httpx.

    Args:
        httpx_module: Модуль httpx.
        base_url: Базовый URL транспорта.
        url: URL запроса.
        client: Установленный httpx-клиент или None.

    Returns:
        URL, по которому можно определить фактический origin запроса.
    """
    base_candidate = base_url
    if client is not None:
        client_base = getattr(client, "base_url", None)
        if client_base is not None:
            client_base_str = str(client_base)
            if client_base_str:
                base_candidate = client_base_str
    try:
        parsed = httpx_module.URL(url)
        if parsed.is_relative_url:
            if base_candidate:
                base_parsed = httpx_module.URL(base_candidate)
                if not base_parsed.is_relative_url:
                    return str(base_parsed.join(parsed))
            return url
        return str(parsed)
    except Exception:
        return url


def _redirect_method_and_body(
    status_code: int,
    method: str,
    json_data: object | None,
    content: bytes | None,
) -> tuple[str, object | None, bytes | None]:
    """Возвращает метод и тело запроса для следующего шага redirect."""
    if status_code == 303 and method != "HEAD":
        return "GET", None, None
    if status_code in (301, 302) and method == "POST":
        return "GET", None, None
    return method, json_data, content


def _next_redirect_step(
    raw: Any,
    method: str,
    json_data: object | None,
    content: bytes | None,
    redirects: int,
) -> tuple[str, str, object | None, bytes | None] | None:
    """Возвращает параметры следующего запроса при redirect или None."""
    status_code = getattr(raw, "status_code", 0)
    if status_code not in _REDIRECT_STATUS_CODES or redirects >= _MAX_REDIRECTS:
        return None
    raw_headers = getattr(raw, "headers", None)
    if raw_headers is None or not hasattr(raw_headers, "get"):
        return None
    location = raw_headers.get("location")
    if not location:
        return None
    raw_url = getattr(raw, "url", None)
    if not raw_url:
        return None
    next_url = urljoin(str(raw_url), str(location))
    next_method, next_json, next_content = _redirect_method_and_body(
        status_code, method, json_data, content
    )
    return next_url, next_method, next_json, next_content


def _headers_for_redirect(
    default_headers: dict[str, str],
    explicit_headers: dict[str, str],
    base_url: str,
    next_url: str,
) -> dict[str, str]:
    """Формирует заголовки для redirect без утечки секретов на чужой origin."""
    merged = merge_headers(
        default_headers, explicit_headers, base_url=base_url, url=next_url
    )
    if not is_same_origin(base_url, next_url):
        blocked = {name.lower() for name in default_headers}
        blocked.update(_SENSITIVE_REDIRECT_HEADERS)
        filtered = CaseInsensitiveHeaders()
        for name, value in merged.items():
            if name.lower() not in blocked:
                filtered[name] = value
        return dict(filtered)
    return merged


@runtime_checkable
class HttpTransport(Protocol):
    """Протокол синхронного HTTP-транспорта."""

    def request(
        self,
        method: str,
        url: str,
        *,
        headers: dict[str, str],
        json_data: object | None = None,
        data: bytes | str | None = None,
        timeout: float | None = None,
    ) -> HttpResponse:
        """Выполняет синхронный HTTP-запрос.

        Args:
            method: HTTP-метод.
            url: Полный URL запроса.
            headers: Заголовки запроса.
            json_data: Данные для JSON-тела запроса.
            data: Сырое тело запроса.
            timeout: Таймаут запроса в секундах.

        Returns:
            Объект HttpResponse.
        """
        ...

    def close(self) -> None:
        """Освобождает ресурсы транспорта."""
        ...


@runtime_checkable
class AsyncHttpTransport(Protocol):
    """Протокол асинхронного HTTP-транспорта."""

    async def request(
        self,
        method: str,
        url: str,
        *,
        headers: dict[str, str],
        json_data: object | None = None,
        data: bytes | str | None = None,
        timeout: float | None = None,
    ) -> HttpResponse:
        """Выполняет асинхронный HTTP-запрос.

        Args:
            method: HTTP-метод.
            url: Полный URL запроса.
            headers: Заголовки запроса.
            json_data: Данные для JSON-тела запроса.
            data: Сырое тело запроса.
            timeout: Таймаут запроса в секундах.

        Returns:
            Объект HttpResponse.
        """
        ...

    async def aclose(self) -> None:
        """Освобождает ресурсы асинхронного транспорта."""
        ...


def _accepts_transport_request(func: object) -> bool:
    """Проверяет, что callable принимает параметры контракта транспорта.

    Args:
        func: Проверяемый callable (обычно ``obj.request``).

    Returns:
        True, если сигнатура совместима с контрактом chutils.
    """
    if not callable(func):
        return False
    try:
        signature = inspect.signature(func)
    except (TypeError, ValueError):
        return False
    parameters = signature.parameters
    if any(
        parameter.kind is inspect.Parameter.VAR_KEYWORD
        for parameter in parameters.values()
    ):
        return True
    required = {"headers", "json_data", "data", "timeout"}
    return required.issubset(parameters)


def is_http_transport(obj: object) -> bool:
    """Проверяет, реализует ли объект синхронный транспортный протокол.

    Args:
        obj: Проверяемый объект.

    Returns:
        True, если объект поддерживает контракт request и close.
    """
    if not isinstance(obj, HttpTransport):
        return False
    return _accepts_transport_request(getattr(obj, "request", None))


def is_async_http_transport(obj: object) -> bool:
    """Проверяет, реализует ли объект асинхронный транспортный протокол.

    Args:
        obj: Проверяемый объект.

    Returns:
        True, если объект поддерживает контракт request и aclose.
    """
    if not isinstance(obj, AsyncHttpTransport):
        return False
    return _accepts_transport_request(getattr(obj, "request", None))


class HttpxSyncTransport:
    """Синхронный HTTP-транспорт на базе httpx.Client.

    Args:
        base_url: Базовый URL, передаваемый создаваемому httpx.Client.
        default_headers: Заголовки по умолчанию для httpx.Client.
        timeout: Таймаут запросов по умолчанию в секундах.
        httpx_transport: Опциональный низкоуровневый httpx-транспорт.
    """

    def __init__(
        self,
        *,
        base_url: str = "",
        default_headers: dict[str, str] | None = None,
        timeout: float | None = 30.0,
        httpx_transport: Any = None,
    ) -> None:
        """Инициализирует транспорт.

        Args:
            base_url: Базовый URL для httpx.Client.
            default_headers: Заголовки по умолчанию.
            timeout: Таймаут запросов в секундах.
            httpx_transport: Опциональный низкоуровневый httpx-транспорт.
        """
        self.base_url = base_url
        self.default_headers = default_headers or {}
        self.timeout = timeout
        self.httpx_transport = httpx_transport
        self._client: Any = None

    @property
    def client(self) -> Any:
        """Текущий httpx.Client (или None)."""
        return self._client

    @client.setter
    def client(self, value: Any) -> None:
        """Устанавливает текущий httpx.Client."""
        self._client = value

    def request(
        self,
        method: str,
        url: str,
        *,
        headers: dict[str, str],
        json_data: object | None = None,
        data: bytes | str | None = None,
        timeout: float | None = None,
    ) -> HttpResponse:
        """Выполняет синхронный запрос через httpx.

        Args:
            method: HTTP-метод.
            url: Полный URL запроса.
            headers: Заголовки запроса.
            json_data: Данные для JSON-тела запроса.
            data: Сырое тело запроса.
            timeout: Таймаут запроса в секундах.

        Returns:
            Объект HttpResponse.

        Raises:
            OptionalDependencyError: Если httpx недоступен.
        """
        from . import client as client_module

        httpx_module = client_module.httpx
        if httpx_module is None:
            from chutils.exceptions import OptionalDependencyError

            raise OptionalDependencyError(
                "Пакет 'httpx' не установлен.",
                dependency="httpx",
                hint="Установите его: pip install chutils[http]",
            )

        validate_request_body(json_data, data)
        content = encode_request_content(data)
        effective_timeout = timeout if timeout is not None else self.timeout
        target_url = _resolve_url_for_origin_check(
            httpx_module, self.base_url, url, self._client
        )
        effective_headers = merge_headers(
            self.default_headers,
            headers,
            base_url=self.base_url,
            url=target_url,
        )
        started = time.perf_counter()
        explicit_headers = headers

        def _perform_with(client_obj: Any) -> Any:
            current_method = method.upper()
            current_url = url
            current_headers = effective_headers
            current_json = json_data
            current_content = content
            redirects = 0
            while True:
                raw = client_obj.request(
                    current_method,
                    current_url,
                    headers=current_headers,
                    json=current_json,
                    content=current_content,
                    timeout=effective_timeout,
                    follow_redirects=False,
                )
                step = _next_redirect_step(
                    raw,
                    current_method,
                    current_json,
                    current_content,
                    redirects,
                )
                if step is None:
                    return raw
                (
                    next_url,
                    current_method,
                    current_json,
                    current_content,
                ) = step
                redirects += 1
                current_url = next_url
                current_headers = _headers_for_redirect(
                    self.default_headers,
                    explicit_headers,
                    self.base_url,
                    next_url,
                )

        if self._client is not None:
            raw = _perform_with(self._client)
        else:
            with httpx_module.Client(
                base_url=self.base_url,
                timeout=effective_timeout,
                transport=self.httpx_transport,
            ) as hx:
                raw = _perform_with(hx)
        return client_module._httpx_to_response(
            raw, fallback_elapsed=time.perf_counter() - started
        )

    def __enter__(self) -> Self:
        """Открывает переиспользуемый httpx.Client, если httpx доступен.

        Returns:
            Сам транспорт.
        """
        from . import client as client_module

        if (
            self._client is None
            and client_module.HTTPX_AVAILABLE
            and client_module.httpx is not None
        ):
            self._client = client_module.httpx.Client(
                base_url=self.base_url,
                timeout=self.timeout,
                transport=self.httpx_transport,
            )
        return self

    def __exit__(self, *args: object) -> None:
        """Закрывает httpx.Client при выходе из контекста."""
        self.close()

    def close(self) -> None:
        """Закрывает httpx.Client и освобождает ресурсы."""
        if self._client is not None:
            try:
                self._client.close()
            except Exception:
                pass
            self._client = None


class HttpxAsyncTransport:
    """Асинхронный HTTP-транспорт на базе httpx.AsyncClient.

    Args:
        base_url: Базовый URL, передаваемый создаваемому httpx.AsyncClient.
        default_headers: Заголовки по умолчанию для httpx.AsyncClient.
        timeout: Таймаут запросов по умолчанию в секундах.
        httpx_transport: Опциональный низкоуровневый асинхронный httpx-транспорт.
    """

    def __init__(
        self,
        *,
        base_url: str = "",
        default_headers: dict[str, str] | None = None,
        timeout: float | None = 30.0,
        httpx_transport: Any = None,
    ) -> None:
        """Инициализирует асинхронный транспорт.

        Args:
            base_url: Базовый URL для httpx.AsyncClient.
            default_headers: Заголовки по умолчанию.
            timeout: Таймаут запросов в секундах.
            httpx_transport: Опциональный низкоуровневый httpx-транспорт.
        """
        self.base_url = base_url
        self.default_headers = default_headers or {}
        self.timeout = timeout
        self.httpx_transport = httpx_transport
        self._client: Any = None

    @property
    def client(self) -> Any:
        """Текущий httpx.AsyncClient (или None)."""
        return self._client

    @client.setter
    def client(self, value: Any) -> None:
        """Устанавливает текущий httpx.AsyncClient."""
        self._client = value

    async def request(
        self,
        method: str,
        url: str,
        *,
        headers: dict[str, str],
        json_data: object | None = None,
        data: bytes | str | None = None,
        timeout: float | None = None,
    ) -> HttpResponse:
        """Выполняет асинхронный запрос через httpx.

        Args:
            method: HTTP-метод.
            url: Полный URL запроса.
            headers: Заголовки запроса.
            json_data: Данные для JSON-тела запроса.
            data: Сырое тело запроса.
            timeout: Таймаут запроса в секундах.

        Returns:
            Объект HttpResponse.

        Raises:
            OptionalDependencyError: Если httpx недоступен.
        """
        from . import client as client_module

        httpx_module = client_module.httpx
        if httpx_module is None:
            from chutils.exceptions import OptionalDependencyError

            raise OptionalDependencyError(
                "Пакет 'httpx' не установлен.",
                dependency="httpx",
                hint="Установите его: pip install chutils[http]",
            )

        validate_request_body(json_data, data)
        content = encode_request_content(data)
        effective_timeout = timeout if timeout is not None else self.timeout
        target_url = _resolve_url_for_origin_check(
            httpx_module, self.base_url, url, self._client
        )
        effective_headers = merge_headers(
            self.default_headers,
            headers,
            base_url=self.base_url,
            url=target_url,
        )
        started = time.perf_counter()
        explicit_headers = headers

        async def _perform_with(client_obj: Any) -> Any:
            current_method = method.upper()
            current_url = url
            current_headers = effective_headers
            current_json = json_data
            current_content = content
            redirects = 0
            while True:
                raw = await client_obj.request(
                    current_method,
                    current_url,
                    headers=current_headers,
                    json=current_json,
                    content=current_content,
                    timeout=effective_timeout,
                    follow_redirects=False,
                )
                step = _next_redirect_step(
                    raw,
                    current_method,
                    current_json,
                    current_content,
                    redirects,
                )
                if step is None:
                    return raw
                (
                    next_url,
                    current_method,
                    current_json,
                    current_content,
                ) = step
                redirects += 1
                current_url = next_url
                current_headers = _headers_for_redirect(
                    self.default_headers,
                    explicit_headers,
                    self.base_url,
                    next_url,
                )

        if self._client is not None:
            raw = await _perform_with(self._client)
        else:
            async with httpx_module.AsyncClient(
                base_url=self.base_url,
                timeout=effective_timeout,
                transport=self.httpx_transport,
            ) as ahx:
                raw = await _perform_with(ahx)
        return client_module._httpx_to_response(
            raw, fallback_elapsed=time.perf_counter() - started
        )

    async def __aenter__(self) -> Self:
        """Открывает переиспользуемый httpx.AsyncClient, если httpx доступен.

        Returns:
            Сам транспорт.
        """
        from . import client as client_module

        if (
            self._client is None
            and client_module.HTTPX_AVAILABLE
            and client_module.httpx is not None
        ):
            self._client = client_module.httpx.AsyncClient(
                base_url=self.base_url,
                timeout=self.timeout,
                transport=self.httpx_transport,
            )
        return self

    async def __aexit__(self, *args: object) -> None:
        """Закрывает httpx.AsyncClient при выходе из контекста."""
        await self.aclose()

    async def aclose(self) -> None:
        """Закрывает httpx.AsyncClient и освобождает ресурсы."""
        if self._client is not None:
            try:
                await self._client.aclose()
            except Exception:
                pass
            self._client = None
