"""
Транспортный слой для UrllibFallbackClient.

Изолирует выполнение HTTP-запросов через стандартную библиотеку
urllib.request от оркестрации и удобных методов клиента.
"""

from __future__ import annotations

import time
import urllib.error
import urllib.request

from chutils.exceptions import HttpClientError

from .response import CaseInsensitiveHeaders, HttpResponse


class UrllibTransport:
    """Выполняет синхронные HTTP-запросы через urllib.request."""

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
            HttpClientError: При сетевой ошибке или HTTP-ошибке 4xx/5xx.
        """
        req = urllib.request.Request(url, data=body, headers=headers, method=method)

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
            content = e.read() if e.fp else b""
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
