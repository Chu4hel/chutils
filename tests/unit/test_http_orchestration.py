"""Тесты оркестрации HTTP-запросов: трекер ответа и исчерпание ретраев."""

from __future__ import annotations

import pytest

from chutils.exceptions import HttpClientError
from chutils.http import HttpClient, HttpResponse
from chutils.http.resilience import ResiliencePolicy


class _FlakyTransport:
    """Сначала возвращает 503, затем бросает чужое исключение с тем же статусом."""

    def __init__(self) -> None:
        self.calls = 0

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
        """Имитирует сбой после первого ответа 503."""
        self.calls += 1
        if self.calls == 1:
            return HttpResponse(503, {}, b"busy", 0.01, url)
        raise HttpClientError(
            "Ошибка транспорта: обрыв соединения",
            status_code=503,
            url=url,
        )

    def close(self) -> None:
        """Освобождает ресурсы (заглушка)."""


def test_exhausted_retries_propagates_foreign_exception_with_same_status() -> None:
    """Исчерпание ретраев не подменяет чужую ошибку старым ответом 503."""
    policy = ResiliencePolicy(
        retries=1,
        retry_delay=0.0,
        retry_on_status_codes=(503,),
        retry_exceptions=(),
    )
    transport = _FlakyTransport()
    client = HttpClient(
        base_url="http://example.com",
        policy=policy,
        transport=transport,
    )

    with pytest.raises(HttpClientError, match="обрыв соединения"):
        client.get("/data")

    assert transport.calls == 2
