"""Регрессии: закрытие HTTPError.fp в обработчиках urllib.error.HTTPError."""

from __future__ import annotations

import io
import urllib.error
from http.client import HTTPMessage
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest

from chutils.commands.pypi import measure_mirror
from chutils.config.providers import HttpConfigProvider
from chutils.config.sse import SseConfigClient
from chutils.dev.mock_server import MockHTTPRequestHandler
from chutils.exceptions import ConfigLoadError


def _http_error(url: str = "http://example.com/x") -> tuple[urllib.error.HTTPError, io.BytesIO]:
    """Создаёт HTTPError с проверяемым файловым объектом."""
    fp = io.BytesIO(b"error body")
    error = urllib.error.HTTPError(url, 500, "Server Error", HTTPMessage(), fp)
    return error, fp


def test_measure_mirror_closes_http_error_fp() -> None:
    """measure_mirror закрывает HTTPError.fp при ошибке зеркала."""
    error, fp = _http_error("https://mirror.example/simple/pkg/")

    with patch("chutils.commands.pypi.urllib.request.urlopen", side_effect=error):
        result = measure_mirror("https://mirror.example/simple", "pkg")

    assert result["error"] == "HTTP 500"
    assert fp.closed is True


def test_http_config_provider_fetch_closes_http_error_fp() -> None:
    """HttpConfigProvider.fetch закрывает HTTPError.fp перед ConfigLoadError."""
    error, fp = _http_error("https://example.com/config.json")
    provider = HttpConfigProvider("https://example.com/config.json")

    with patch("chutils.config.providers.urllib.request.urlopen", side_effect=error):
        with pytest.raises(ConfigLoadError):
            provider.fetch()

    assert fp.closed is True


def test_sse_client_closes_http_error_fp() -> None:
    """SseConfigClient закрывает HTTPError.fp при ошибке подключения."""
    error, fp = _http_error("http://example.com/sse")
    client = SseConfigClient("http://example.com/sse")

    with patch("chutils.config.sse.urllib.request.urlopen", side_effect=error):
        with pytest.raises(urllib.error.HTTPError):
            client._connect_and_stream()

    assert fp.closed is True


def test_mock_server_proxy_closes_http_error_fp() -> None:
    """Прокси mock_server закрывает HTTPError.fp после пересылки ошибки."""
    error, fp = _http_error("http://backend.example/api")
    fake_handler = SimpleNamespace(
        path="/api",
        headers={},
        rfile=io.BytesIO(b""),
        wfile=io.BytesIO(),
        send_response=MagicMock(),
        send_header=MagicMock(),
        end_headers=MagicMock(),
        runner=MagicMock(proxy_fallback="http://backend.example"),
    )

    with patch("chutils.dev.mock_server.urllib.request.urlopen", side_effect=error):
        MockHTTPRequestHandler.proxy_request(fake_handler, "GET")  # type: ignore[arg-type]

    assert fp.closed is True
    assert fake_handler.wfile.getvalue() == b"error body"
