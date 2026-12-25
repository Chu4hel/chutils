"""Тесты транспортного контракта HTTP-клиентов."""

from __future__ import annotations

import asyncio
from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from chutils.exceptions import OptionalDependencyError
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
from chutils.http.urllib_transport import UrllibTransport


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


def test_protocols_reject_arbitrary_object() -> None:
    """Объект без request/close не считается транспортом."""
    assert is_http_transport(object()) is False
    assert is_async_http_transport(object()) is False


def test_protocols_reject_httpx_clients() -> None:
    """httpx.Client/AsyncClient не являются транспортами chutils."""
    httpx = pytest.importorskip("httpx")
    sync_client = httpx.Client()
    async_client = httpx.AsyncClient()
    try:
        assert is_http_transport(sync_client) is False
        assert is_async_http_transport(async_client) is False
    finally:
        sync_client.close()
        asyncio.run(async_client.aclose())


def test_http_client_rejects_json_and_data_together() -> None:
    """HttpClient поднимает ValueError при json_data и data одновременно."""
    client = HttpClient(transport=_SyncTransport())

    with pytest.raises(ValueError):
        client.post("/x", json_data={"a": 1}, data=b"raw")


def test_async_http_client_rejects_json_and_data_together() -> None:
    """AsyncHttpClient поднимает ValueError при json_data и data одновременно."""
    transport = _AsyncTransport()

    async def scenario() -> None:
        client = AsyncHttpClient(transport=transport)
        async with client:
            await client.post("/x", json_data={"a": 1}, data=b"raw")

    with pytest.raises(ValueError):
        asyncio.run(scenario())


def test_urllib_transport_rejects_json_and_data_together() -> None:
    """UrllibTransport поднимает ValueError до обращения к сети."""
    transport = UrllibTransport()
    with patch("chutils.http.urllib_transport._open_url") as mock_urlopen:
        mock_urlopen.side_effect = AssertionError("сеть не должна вызываться")
        with pytest.raises(ValueError):
            transport.request(
                "POST",
                "http://example.com/x",
                headers={},
                json_data={"a": 1},
                data=b"raw",
            )


def _make_fake_httpx_response() -> MagicMock:
    """Создаёт минимальный мок httpx-ответа для _httpx_to_response."""
    fake_response = MagicMock()
    fake_response.status_code = 200
    fake_response.headers = {}
    fake_response.content = b"ok"
    fake_response.url = "http://example.com/p"
    fake_response.elapsed.total_seconds.return_value = 0.01
    return fake_response


def test_httpx_sync_transport_single_shot_uses_defaults() -> None:
    """Разовый httpx.Client получает дефолты и timeout транспорта."""
    fake_client = MagicMock()
    fake_client.__enter__.return_value = fake_client
    fake_client.request.return_value = _make_fake_httpx_response()
    fake_httpx = MagicMock()
    fake_httpx.Client.return_value = fake_client

    with patch("chutils.http.client.httpx", fake_httpx):
        transport = HttpxSyncTransport(
            base_url="http://example.com",
            default_headers={"X-A": "1"},
            timeout=10.0,
        )
        resp = transport.request("GET", "/p", headers={}, timeout=None)

    assert resp.status_code == 200
    ctor_kwargs = fake_httpx.Client.call_args.kwargs
    assert ctor_kwargs["base_url"] == "http://example.com"
    assert "headers" not in ctor_kwargs
    assert ctor_kwargs["timeout"] == 10.0
    request_kwargs = fake_client.request.call_args.kwargs
    assert request_kwargs["headers"] == {"X-A": "1"}
    assert request_kwargs["timeout"] == 10.0


def test_httpx_async_transport_single_shot_uses_defaults() -> None:
    """Разовый httpx.AsyncClient получает дефолты и timeout транспорта."""
    fake_client = MagicMock()
    fake_client.__aenter__ = AsyncMock(return_value=fake_client)
    fake_client.__aexit__ = AsyncMock(return_value=None)
    fake_client.request = AsyncMock(return_value=_make_fake_httpx_response())
    fake_httpx = MagicMock()
    fake_httpx.AsyncClient.return_value = fake_client

    async def scenario() -> HttpResponse:
        with patch("chutils.http.client.httpx", fake_httpx):
            transport = HttpxAsyncTransport(
                base_url="http://example.com",
                default_headers={"X-A": "1"},
                timeout=10.0,
            )
            return await transport.request("GET", "/p", headers={}, timeout=None)

    resp = asyncio.run(scenario())

    assert resp.status_code == 200
    ctor_kwargs = fake_httpx.AsyncClient.call_args.kwargs
    assert ctor_kwargs["base_url"] == "http://example.com"
    assert "headers" not in ctor_kwargs
    assert ctor_kwargs["timeout"] == 10.0
    request_kwargs = fake_client.request.call_args.kwargs
    assert request_kwargs["headers"] == {"X-A": "1"}
    assert request_kwargs["timeout"] == 10.0


class _LowLevelTransport:
    """Низкоуровневый httpx-подобный транспорт без сигнатуры HttpTransport."""

    def handle_request(self, request: object) -> object:
        """Обрабатывает запрос (заглушка)."""
        return request

    def close(self) -> None:
        """Освобождает ресурсы (заглушка)."""


def test_http_client_fails_on_low_level_transport_without_httpx() -> None:
    """При отсутствии httpx переданный низкоуровневый транспорт не теряется."""
    with (
        patch("chutils.http.client.HTTPX_AVAILABLE", False),
        patch("chutils.http.client.httpx", None),
    ):
        with pytest.raises((OptionalDependencyError, ValueError)):
            HttpClient(
                base_url="http://example.com",
                transport=_LowLevelTransport(),
            )


def test_custom_transport_client_setter_roundtrip() -> None:
    """Запись _httpx_client симметрична чтению для кастомного транспорта."""
    transport = _SyncTransport()
    transport.client = None  # type: ignore[attr-defined]
    client = HttpClient(transport=transport)
    sentinel = object()

    client._httpx_client = sentinel

    assert client._httpx_client is sentinel
