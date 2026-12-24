"""Тесты транспортного контракта HTTP-клиентов."""

from __future__ import annotations

import asyncio
from typing import Any
from unittest.mock import patch

from chutils.http import (
    AsyncHttpClient,
    AsyncHttpTransport,
    HttpClient,
    HttpResponse,
    HttpTransport,
    HttpxAsyncTransport,
    HttpxSyncTransport,
    UrllibFallbackClient,
)
from chutils.http.transport import is_async_http_transport, is_http_transport


class _SyncTransport:
    """Тестовый синхронный транспорт."""

    def __init__(self) -> None:
        self.calls: list[dict[str, Any]] = []
        self.closed = 0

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
        """Сохраняет параметры запроса и возвращает фиксированный ответ.

        Args:
            method: HTTP-метод.
            url: URL запроса.
            headers: Заголовки запроса.
            json_data: JSON-тело запроса.
            data: Сырое тело запроса.
            timeout: Таймаут запроса.

        Returns:
            Фиксированный HttpResponse.
        """
        self.calls.append(
            {
                "method": method,
                "url": url,
                "headers": headers,
                "json_data": json_data,
                "data": data,
                "timeout": timeout,
            }
        )
        return HttpResponse(200, {}, b"ok", 0.01, url)

    def close(self) -> None:
        """Учитывает закрытие транспорта."""
        self.closed += 1


class _AsyncTransport:
    """Тестовый асинхронный транспорт."""

    def __init__(self) -> None:
        self.calls: list[dict[str, Any]] = []
        self.closed = 0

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
        """Сохраняет параметры запроса и возвращает фиксированный ответ.

        Args:
            method: HTTP-метод.
            url: URL запроса.
            headers: Заголовки запроса.
            json_data: JSON-тело запроса.
            data: Сырое тело запроса.
            timeout: Таймаут запроса.

        Returns:
            Фиксированный HttpResponse.
        """
        self.calls.append(
            {
                "method": method,
                "url": url,
                "headers": headers,
                "json_data": json_data,
                "data": data,
                "timeout": timeout,
            }
        )
        return HttpResponse(200, {}, b"ok", 0.01, url)

    async def aclose(self) -> None:
        """Учитывает закрытие транспорта."""
        self.closed += 1


def test_sync_custom_transport_used_by_http_client() -> None:
    """HttpClient использует переданный HttpTransport без httpx."""
    transport = _SyncTransport()
    with (
        patch("chutils.http.client.HTTPX_AVAILABLE", False),
        patch("chutils.http.client.httpx", None),
    ):
        client = HttpClient(
            base_url="http://example.com",
            timeout=12.0,
            transport=transport,
        )
        with client:
            resp = client.post(
                "/items",
                headers={"X-Req": "1"},
                json_data={"a": 1},
            )

    assert resp.content == b"ok"
    assert is_http_transport(transport)
    assert transport.calls == [
        {
            "method": "POST",
            "url": "http://example.com/items",
            "headers": {"X-Req": "1"},
            "json_data": {"a": 1},
            "data": None,
            "timeout": 12.0,
        }
    ]
    assert transport.closed == 1


def test_urllib_fallback_accepts_custom_transport() -> None:
    """UrllibFallbackClient использует переданный транспорт."""
    transport = _SyncTransport()
    with UrllibFallbackClient(
        base_url="http://example.com",
        timeout=5.0,
        transport=transport,
    ) as client:
        resp = client.post("/x", json_data={"k": "v"})

    assert resp.content == b"ok"
    assert transport.calls[0]["json_data"] == {"k": "v"}
    assert transport.calls[0]["timeout"] == 5.0
    assert transport.closed == 1


def test_async_custom_transport_used_by_async_http_client() -> None:
    """AsyncHttpClient использует переданный AsyncHttpTransport без httpx."""
    transport = _AsyncTransport()

    async def scenario() -> HttpResponse:
        with (
            patch("chutils.http.client.HTTPX_AVAILABLE", False),
            patch("chutils.http.client.httpx", None),
        ):
            client = AsyncHttpClient(
                base_url="http://example.com",
                timeout=7.0,
                transport=transport,
            )
            async with client:
                return await client.put("/x", data=b"raw")

    resp = asyncio.run(scenario())

    assert resp.content == b"ok"
    assert is_async_http_transport(transport)
    assert len(transport.calls) == 1
    assert transport.calls[0]["method"] == "PUT"
    assert transport.calls[0]["url"] == "http://example.com/x"
    assert transport.calls[0]["data"] == b"raw"
    assert transport.calls[0]["timeout"] == 7.0
    assert transport.closed == 1


def test_builtin_transports_match_protocols() -> None:
    """Встроенные httpx-транспорты соответствуют протоколам."""
    sync_transport = HttpxSyncTransport()
    async_transport = HttpxAsyncTransport()

    assert isinstance(sync_transport, HttpTransport)
    assert isinstance(async_transport, AsyncHttpTransport)
    assert is_http_transport(sync_transport)
    assert is_async_http_transport(async_transport)
