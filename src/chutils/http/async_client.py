"""
Модуль chutils.http.async_client — AsyncHttpClient.

Предоставляет:
- `AsyncHttpClient` — асинхронный HTTP-клиент на httpx (требует httpx).
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any, Self

from chutils.env import require_dependency

from . import client
from .orchestration import (
    AttemptTracker,
    build_url,
    merge_headers,
    raise_for_retry_status,
    run_with_policy_async,
)
from .response import HttpResponse
from .transport import HttpxAsyncTransport, is_async_http_transport

if TYPE_CHECKING:
    from .resilience import ResiliencePolicy


# ─── AsyncHttpClient ──────────────────────────────────────────────────────────


class AsyncHttpClient:
    """Асинхронный HTTP-клиент на базе httpx.AsyncClient.

    Требует установленного `httpx`. При его отсутствии вызывает
    `OptionalDependencyError` при инициализации.

    Args:
        base_url: Базовый URL-префикс для всех запросов.
        default_headers: Заголовки по умолчанию.
        timeout: Таймаут запросов в секундах.
        policy: Политика отказоустойчивости.
        sensitive_headers: Дополнительные заголовки для маскирования.
        transport: Опциональный `AsyncHttpTransport` (протокол chutils) или
            низкоуровневый httpx-транспорт (например, `httpx.MockTransport`).

    Example:
        ```python
        from chutils.http import AsyncHttpClient, ResiliencePolicy

        policy = ResiliencePolicy(retries=2, timeout=5.0)
        async with AsyncHttpClient(
            base_url="https://api.example.com", policy=policy
        ) as client:
            resp = await client.get("/status")
            resp.raise_for_status()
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
        """Инициализирует AsyncHttpClient.

        Args:
            base_url: Базовый URL для всех запросов.
            default_headers: Заголовки по умолчанию.
            timeout: Таймаут в секундах.
            policy: Политика отказоустойчивости.
            sensitive_headers: Имена заголовков для маскирования.
            transport: Опциональный AsyncHttpTransport или низкоуровневый httpx-транспорт.

        Raises:
            OptionalDependencyError: Если httpx не установлен и не передан
                AsyncHttpTransport.
        """
        self.base_url = base_url.rstrip("/")
        self.default_headers: dict[str, str] = default_headers or {}
        self.timeout = timeout
        self.policy = policy
        self.transport: Any = transport
        self._use_custom_transport = is_async_http_transport(transport)
        if not self._use_custom_transport:
            require_dependency(
                "httpx",
                available=bool(
                    client.HTTPX_AVAILABLE and client.httpx is not None
                ),
                message="AsyncHttpClient требует httpx.",
                hint="Установите его: pip install chutils[http]",
            )
            self._transport: Any = HttpxAsyncTransport(
                base_url=self.base_url,
                default_headers=self.default_headers,
                timeout=self.timeout,
                httpx_transport=transport,
            )
        else:
            self._transport = transport
        self._extra_sensitive: frozenset[str] = frozenset(
            h.lower() for h in (sensitive_headers or set())
        )

    @property
    def _async_client(self) -> Any:
        """Возвращает текущий httpx.AsyncClient транспорта.

        Returns:
            Экземпляр httpx.AsyncClient или None.
        """
        async_client = getattr(self._transport, "client", None)
        return async_client

    @_async_client.setter
    def _async_client(self, value: Any) -> None:
        """Устанавливает текущий httpx.AsyncClient транспорта.

        Args:
            value: Экземпляр httpx.AsyncClient или None.
        """
        if isinstance(self._transport, HttpxAsyncTransport):
            self._transport.client = value

    def _build_url(self, path: str) -> str:
        """Строит полный URL.

        Args:
            path: Путь или абсолютный URL.

        Returns:
            Полный URL.
        """
        return build_url(self.base_url, path)

    async def request(
        self,
        method: str,
        path: str,
        *,
        headers: dict[str, str] | None = None,
        json_data: object | None = None,
        data: bytes | str | None = None,
        timeout: float | None = None,
    ) -> HttpResponse:
        """Выполняет асинхронный HTTP-запрос.

        Args:
            method: HTTP-метод (GET, POST, PUT, DELETE, PATCH).
            path: Путь или абсолютный URL.
            headers: Дополнительные заголовки.
            json_data: Данные для JSON-тела.
            data: Сырое тело запроса.
            timeout: Таймаут для этого конкретного запроса.

        Returns:
            Объект HttpResponse.
        """
        url = self._build_url(path)
        effective_timeout = timeout if timeout is not None else self.timeout
        merged_headers = merge_headers(self.default_headers, headers)

        client.logger.debug(
            "→ async %s %s  headers=%s",
            method.upper(),
            url,
            client._mask_headers(merged_headers, self._extra_sensitive),
        )

        tracker = AttemptTracker()

        async def _call() -> HttpResponse:
            response = await self._transport.request(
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

        resp = await run_with_policy_async(self.policy, _call, tracker)

        assert isinstance(resp, HttpResponse)

        client.logger.debug(
            "← async %s %s  status=%d  elapsed=%.3fs",
            method.upper(),
            url,
            resp.status_code,
            resp.elapsed,
        )
        return resp

    async def get(
        self,
        path: str,
        *,
        headers: dict[str, str] | None = None,
        timeout: float | None = None,
    ) -> HttpResponse:
        """Выполняет async GET-запрос.

        Args:
            path: Путь или абсолютный URL.
            headers: Дополнительные заголовки.
            timeout: Таймаут запроса.

        Returns:
            Объект HttpResponse.
        """
        return await self.request("GET", path, headers=headers, timeout=timeout)

    async def post(
        self,
        path: str,
        *,
        headers: dict[str, str] | None = None,
        json_data: object | None = None,
        data: bytes | str | None = None,
        timeout: float | None = None,
    ) -> HttpResponse:
        """Выполняет async POST-запрос.

        Args:
            path: Путь или абсолютный URL.
            headers: Дополнительные заголовки.
            json_data: Данные для JSON-тела.
            data: Сырое тело.
            timeout: Таймаут запроса.

        Returns:
            Объект HttpResponse.
        """
        return await self.request(
            "POST",
            path,
            headers=headers,
            json_data=json_data,
            data=data,
            timeout=timeout,
        )

    async def put(
        self,
        path: str,
        *,
        headers: dict[str, str] | None = None,
        json_data: object | None = None,
        data: bytes | str | None = None,
        timeout: float | None = None,
    ) -> HttpResponse:
        """Выполняет async PUT-запрос.

        Args:
            path: Путь или абсолютный URL.
            headers: Дополнительные заголовки.
            json_data: Данные для JSON-тела.
            data: Сырое тело.
            timeout: Таймаут запроса.

        Returns:
            Объект HttpResponse.
        """
        return await self.request(
            "PUT",
            path,
            headers=headers,
            json_data=json_data,
            data=data,
            timeout=timeout,
        )

    async def delete(
        self,
        path: str,
        *,
        headers: dict[str, str] | None = None,
        timeout: float | None = None,
    ) -> HttpResponse:
        """Выполняет async DELETE-запрос.

        Args:
            path: Путь или абсолютный URL.
            headers: Дополнительные заголовки.
            timeout: Таймаут запроса.

        Returns:
            Объект HttpResponse.
        """
        return await self.request("DELETE", path, headers=headers, timeout=timeout)

    async def patch(
        self,
        path: str,
        *,
        headers: dict[str, str] | None = None,
        json_data: object | None = None,
        data: bytes | str | None = None,
        timeout: float | None = None,
    ) -> HttpResponse:
        """Выполняет async PATCH-запрос.

        Args:
            path: Путь или абсолютный URL.
            headers: Дополнительные заголовки.
            json_data: Данные для JSON-тела.
            data: Сырое тело.
            timeout: Таймаут запроса.

        Returns:
            Объект HttpResponse.
        """
        return await self.request(
            "PATCH",
            path,
            headers=headers,
            json_data=json_data,
            data=data,
            timeout=timeout,
        )

    async def aclose(self) -> None:
        """Закрывает async-клиент и освобождает ресурсы."""
        aclose = getattr(self._transport, "aclose", None)
        if callable(aclose):
            try:
                await aclose()
            except Exception:
                pass

    async def __aenter__(self) -> Self:
        """Поддержка async-контекстного менеджера.

        Returns:
            Сам экземпляр клиента.
        """
        enter = getattr(self._transport, "__aenter__", None)
        if callable(enter):
            await enter()
        return self

    async def __aexit__(self, *args: object) -> None:
        """Закрывает async-клиент при выходе из контекстного менеджера."""
        await self.aclose()
