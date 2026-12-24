"""
Транспортный контракт HTTP-клиентов и встроенные реализации на базе httpx.

Новый транспорт достаточно реализовать по протоколу HttpTransport или
AsyncHttpTransport и передать его в параметр transport соответствующего клиента.
"""

from __future__ import annotations

import time
from typing import Any, Protocol, Self, runtime_checkable

from .orchestration import (
    _accepts_transport_request,
    encode_request_content,
    is_same_origin,
    merge_headers,
    validate_request_body,
)
from .redirects import (
    _MAX_REDIRECTS,
    _REDIRECT_STATUS_CODES,
    _SENSITIVE_REDIRECT_HEADERS,
    _client_allows_redirects,
    _client_has_cookies,
    _headers_for_redirect,
    _next_redirect_step,
    _resolve_url_for_origin_check,
    _response_sets_cookie,
)
from .response import HttpResponse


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
        protected_names = frozenset(
            {name.lower() for name in self.default_headers}
        ) | frozenset(getattr(headers, "default_header_names", ()))
        effective_headers = merge_headers(
            self.default_headers,
            headers,
            base_url=self.base_url,
            url=target_url,
        )
        started = time.perf_counter()
        explicit_headers = headers
        follow_redirects = (
            self._client is not None
            and _client_allows_redirects(self._client)
        )

        def _perform_with(client_obj: Any) -> Any:
            current_method = method.upper()
            current_url = url
            current_headers = effective_headers
            current_json = json_data
            current_content = content
            redirects = 0
            next_request: Any = None
            origin_url = target_url
            origin_recorded = False
            suppress_client_auth = False
            max_redirects_raw = getattr(client_obj, "max_redirects", None)
            max_redirects = (
                max_redirects_raw
                if isinstance(max_redirects_raw, int) and max_redirects_raw >= 0
                else _MAX_REDIRECTS
            )
            while True:
                if next_request is not None:
                    if not is_same_origin(
                        origin_url, str(next_request.url)
                    ):
                        suppress_client_auth = True
                    send_kwargs: dict[str, Any] = {
                        "follow_redirects": False,
                    }
                    if suppress_client_auth:
                        send_kwargs["auth"] = None
                    raw = client_obj.send(next_request, **send_kwargs)
                    previous_request = next_request
                    next_request = None
                else:
                    if redirects > 0 and not is_same_origin(
                        origin_url, current_url
                    ):
                        suppress_client_auth = True
                    request_kwargs: dict[str, Any] = {
                        "headers": current_headers,
                        "json": current_json,
                        "content": current_content,
                        "timeout": effective_timeout,
                        "follow_redirects": False,
                    }
                    if suppress_client_auth:
                        request_kwargs["auth"] = None
                    raw = client_obj.request(
                        current_method, current_url, **request_kwargs
                    )
                    previous_request = getattr(raw, "request", None)
                if not origin_recorded:
                    actual_url = getattr(previous_request, "url", None)
                    if actual_url is None:
                        actual_url = getattr(raw, "url", None)
                    if actual_url is not None:
                        origin_url = str(actual_url)
                    origin_recorded = True

                status_code = getattr(raw, "status_code", 0)
                if (
                    not follow_redirects
                    or status_code not in _REDIRECT_STATUS_CODES
                ):
                    return raw
                raw_headers = getattr(raw, "headers", None)
                if raw_headers is None or not hasattr(raw_headers, "get"):
                    return raw
                location = raw_headers.get("location")
                if not location:
                    return raw
                if redirects >= max_redirects:
                    raise httpx_module.TooManyRedirects(
                        "Exceeded maximum allowed redirects.",
                        request=previous_request,
                    )

                build_redirect = getattr(
                    client_obj, "_build_redirect_request", None
                )
                if (
                    previous_request is not None
                    and isinstance(previous_request, httpx_module.Request)
                    and callable(build_redirect)
                ):
                    candidate = build_redirect(previous_request, raw)
                    next_url = str(candidate.url)
                    blocked: set[str] = set()
                    if not is_same_origin(self.base_url, next_url):
                        blocked.update(
                            name.lower() for name in self.default_headers
                        )
                        blocked.update(protected_names)
                    if not is_same_origin(origin_url, next_url):
                        blocked.update(_SENSITIVE_REDIRECT_HEADERS)
                    for name in list(candidate.headers):
                        if name.lower() in blocked:
                            del candidate.headers[name]
                    next_request = candidate
                    redirects += 1
                    continue

                step = _next_redirect_step(
                    raw,
                    current_method,
                    current_json,
                    current_content,
                    redirects,
                    follow_redirects=follow_redirects,
                )
                if step is None:
                    return raw
                (
                    next_url,
                    current_method,
                    current_json,
                    current_content,
                    body_dropped,
                ) = step
                redirects += 1
                current_url = next_url
                current_headers = _headers_for_redirect(
                    self.default_headers,
                    explicit_headers,
                    self.base_url,
                    next_url,
                    protected_names=protected_names,
                    origin_url=origin_url,
                    suppress_sensitive=suppress_client_auth,
                    drop_cookie=(
                        _response_sets_cookie(raw)
                        or _client_has_cookies(client_obj)
                    ),
                    body_dropped=body_dropped,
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
        protected_names = frozenset(
            {name.lower() for name in self.default_headers}
        ) | frozenset(getattr(headers, "default_header_names", ()))
        effective_headers = merge_headers(
            self.default_headers,
            headers,
            base_url=self.base_url,
            url=target_url,
        )
        started = time.perf_counter()
        explicit_headers = headers
        follow_redirects = (
            self._client is not None
            and _client_allows_redirects(self._client)
        )

        async def _perform_with(client_obj: Any) -> Any:
            current_method = method.upper()
            current_url = url
            current_headers = effective_headers
            current_json = json_data
            current_content = content
            redirects = 0
            next_request: Any = None
            origin_url = target_url
            origin_recorded = False
            suppress_client_auth = False
            max_redirects_raw = getattr(client_obj, "max_redirects", None)
            max_redirects = (
                max_redirects_raw
                if isinstance(max_redirects_raw, int) and max_redirects_raw >= 0
                else _MAX_REDIRECTS
            )
            while True:
                if next_request is not None:
                    if not is_same_origin(
                        origin_url, str(next_request.url)
                    ):
                        suppress_client_auth = True
                    send_kwargs: dict[str, Any] = {
                        "follow_redirects": False,
                    }
                    if suppress_client_auth:
                        send_kwargs["auth"] = None
                    raw = await client_obj.send(next_request, **send_kwargs)
                    previous_request = next_request
                    next_request = None
                else:
                    if redirects > 0 and not is_same_origin(
                        origin_url, current_url
                    ):
                        suppress_client_auth = True
                    request_kwargs: dict[str, Any] = {
                        "headers": current_headers,
                        "json": current_json,
                        "content": current_content,
                        "timeout": effective_timeout,
                        "follow_redirects": False,
                    }
                    if suppress_client_auth:
                        request_kwargs["auth"] = None
                    raw = await client_obj.request(
                        current_method, current_url, **request_kwargs
                    )
                    previous_request = getattr(raw, "request", None)
                if not origin_recorded:
                    actual_url = getattr(previous_request, "url", None)
                    if actual_url is None:
                        actual_url = getattr(raw, "url", None)
                    if actual_url is not None:
                        origin_url = str(actual_url)
                    origin_recorded = True

                status_code = getattr(raw, "status_code", 0)
                if (
                    not follow_redirects
                    or status_code not in _REDIRECT_STATUS_CODES
                ):
                    return raw
                raw_headers = getattr(raw, "headers", None)
                if raw_headers is None or not hasattr(raw_headers, "get"):
                    return raw
                location = raw_headers.get("location")
                if not location:
                    return raw
                if redirects >= max_redirects:
                    raise httpx_module.TooManyRedirects(
                        "Exceeded maximum allowed redirects.",
                        request=previous_request,
                    )

                build_redirect = getattr(
                    client_obj, "_build_redirect_request", None
                )
                if (
                    previous_request is not None
                    and isinstance(previous_request, httpx_module.Request)
                    and callable(build_redirect)
                ):
                    candidate = build_redirect(previous_request, raw)
                    next_url = str(candidate.url)
                    blocked: set[str] = set()
                    if not is_same_origin(self.base_url, next_url):
                        blocked.update(
                            name.lower() for name in self.default_headers
                        )
                        blocked.update(protected_names)
                    if not is_same_origin(origin_url, next_url):
                        blocked.update(_SENSITIVE_REDIRECT_HEADERS)
                    for name in list(candidate.headers):
                        if name.lower() in blocked:
                            del candidate.headers[name]
                    next_request = candidate
                    redirects += 1
                    continue

                step = _next_redirect_step(
                    raw,
                    current_method,
                    current_json,
                    current_content,
                    redirects,
                    follow_redirects=follow_redirects,
                )
                if step is None:
                    return raw
                (
                    next_url,
                    current_method,
                    current_json,
                    current_content,
                    body_dropped,
                ) = step
                redirects += 1
                current_url = next_url
                current_headers = _headers_for_redirect(
                    self.default_headers,
                    explicit_headers,
                    self.base_url,
                    next_url,
                    protected_names=protected_names,
                    origin_url=origin_url,
                    suppress_sensitive=suppress_client_auth,
                    drop_cookie=(
                        _response_sets_cookie(raw)
                        or _client_has_cookies(client_obj)
                    ),
                    body_dropped=body_dropped,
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
