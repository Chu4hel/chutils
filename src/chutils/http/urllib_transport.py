"""
Транспортный слой для UrllibFallbackClient.

Изолирует выполнение HTTP-запросов через стандартную библиотеку
urllib.request от оркестрации и удобных методов клиента.
"""

from __future__ import annotations

import json
import time
import urllib.error
import urllib.request

from chutils.exceptions import HttpClientError

from .orchestration import encode_request_content
from .response import CaseInsensitiveHeaders, HttpResponse

_RealRequest = urllib.request.Request
"""Сохранённая ссылка на класс Request для безопасной проверки isinstance."""


class UrllibTransport:
    """Выполняет синхронные HTTP-запросы через urllib.request."""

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
        """Формирует HTTP-запрос с телом и отправляет его через urllib.

        Args:
            method: HTTP-метод (GET, POST и т.д.).
            url: Полный URL.
            headers: Заголовки запроса.
            json_data: Данные для JSON-тела запроса.
            data: Сырое тело запроса в bytes или str.
            timeout: Таймаут в секундах.

        Returns:
            Объект HttpResponse.

        Raises:
            HttpClientError: При сетевой ошибке.
            ValueError: Если переданы одновременно json_data и data.
        """
        if json_data is not None and data is not None:
            raise ValueError("Нельзя передавать json_data и data одновременно.")
        request_headers = dict(headers)
        body: bytes | None = None
        if json_data is not None:
            body = json.dumps(json_data).encode("utf-8")
            request_headers.setdefault("Content-Type", "application/json")
        elif data is not None:
            body = encode_request_content(data)
        return self.send(method.upper(), url, request_headers, body, timeout)

    def close(self) -> None:
        """Освобождает ресурсы транспорта (no-op для urllib)."""

    def send(
        self,
        method: str,
        url: str,
        headers: dict[str, str],
        body: bytes | None,
        timeout: float | None,
    ) -> HttpResponse:
        """Выполняет HTTP-запрос через urllib.

        Args:
            method: HTTP-метод (GET, POST и т.д.).
            url: Полный URL.
            headers: Заголовки запроса.
            body: Тело запроса в байтах или None.
            timeout: Таймаут в секундах.

        Returns:
            Объект HttpResponse.

        Raises:
            HttpClientError: При сетевой ошибке (URLError). Для HTTP-ошибок
                4xx/5xx возвращается HttpResponse с соответствующим статусом.
        """
        req = urllib.request.Request(url, data=body, headers=headers, method=method)
        if isinstance(req, _RealRequest):
            # Переносим заголовки в unredirected_hdrs: они отправляются в
            # исходном запросе, но stdlib не копирует их в redirect-запросы.
            moved_headers = {
                name: req.headers.pop(name) for name in list(req.headers)
            }
            for name, value in moved_headers.items():
                req.unredirected_hdrs[name.capitalize()] = value

        start = time.monotonic()
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                content = resp.read()
                elapsed = time.monotonic() - start
                resp_headers = CaseInsensitiveHeaders(dict(resp.headers.items()))
                return HttpResponse(
                    status_code=resp.status,
                    headers=resp_headers,
                    content=content,
                    elapsed=elapsed,
                    url=resp.url,
                )
        except urllib.error.HTTPError as e:
            elapsed = time.monotonic() - start
            try:
                content = e.read() if e.fp else b""
            finally:
                e.close()
            resp_headers = (
                CaseInsensitiveHeaders(dict(e.headers.items()))
                if e.headers
                else CaseInsensitiveHeaders()
            )
            return HttpResponse(
                status_code=e.code,
                headers=resp_headers,
                content=content,
                elapsed=elapsed,
                url=url,
            )
        except urllib.error.URLError as e:
            raise HttpClientError(
                f"Сетевая ошибка при запросе {method} {url}: {e.reason}",
                url=url,
                method=method,
            ) from e
