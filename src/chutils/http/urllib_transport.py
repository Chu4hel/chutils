"""
Транспортный слой для UrllibFallbackClient.

Изолирует выполнение HTTP-запросов через стандартную библиотеку
urllib.request от оркестрации и удобных методов клиента.
"""

from __future__ import annotations

import copy
import json
import time
import urllib.error
import urllib.request
from typing import Any

from chutils.exceptions import HttpClientError

from .orchestration import encode_request_content, is_same_origin
from .response import CaseInsensitiveHeaders, HttpResponse

_CONTENT_HEADERS = frozenset(
    {"content-length", "content-type", "transfer-encoding"}
)


def _sanitize_redirect_request(
    req: urllib.request.Request,
    new_req: urllib.request.Request | None,
) -> urllib.request.Request | None:
    """Очищает заголовки redirect при смене origin или метода на GET/HEAD."""
    if new_req is None:
        return None
    if not is_same_origin(req.full_url, new_req.full_url):
        new_req.headers.clear()
        new_req.unredirected_hdrs.clear()
    elif new_req.get_method() in ("GET", "HEAD"):
        for name in list(new_req.headers):
            if name.lower() in _CONTENT_HEADERS:
                new_req.headers.pop(name, None)
        for name in list(new_req.unredirected_hdrs):
            if name.lower() in _CONTENT_HEADERS:
                new_req.unredirected_hdrs.pop(name, None)
    return new_req


class _OriginSafeRedirectHandler(urllib.request.HTTPRedirectHandler):
    """Обрабатывает redirect с учётом origin и заголовков запроса."""

    def redirect_request(
        self,
        req: urllib.request.Request,
        fp: Any,
        code: int,
        msg: str,
        headers: Any,
        newurl: str,
    ) -> urllib.request.Request | None:
        """Создаёт запрос для redirect с очисткой заголовков при смене origin.

        Args:
            req: Исходный запрос.
            fp: Файловый объект ответа (передаётся в базовый обработчик).
            code: Код HTTP-ответа redirect.
            msg: Текстовое сообщение HTTP-ответа.
            headers: Заголовки HTTP-ответа.
            newurl: Целевой URL redirect.

        Returns:
            Новый запрос или None, если redirect не выполняется.
        """
        new_req = super().redirect_request(
            req, fp, code, msg, headers, newurl
        )
        return _sanitize_redirect_request(req, new_req)


_OPENER = urllib.request.build_opener(_OriginSafeRedirectHandler())


def _clone_handler_with_safe_redirect(
    handler: urllib.request.BaseHandler,
) -> urllib.request.BaseHandler:
    """Копирует обработчик opener, добавляя очистку заголовков redirect."""
    cloned = copy.copy(handler)
    redirect_request = getattr(cloned, "redirect_request", None)
    if callable(redirect_request):
        def _safe_redirect_request(
            req: urllib.request.Request,
            fp: Any,
            code: int,
            msg: str,
            headers: Any,
            newurl: str,
        ) -> urllib.request.Request | None:
            new_req = redirect_request(req, fp, code, msg, headers, newurl)
            return _sanitize_redirect_request(req, new_req)
        setattr(cloned, "redirect_request", _safe_redirect_request)
    return cloned


def _opener_for_request() -> urllib.request.OpenerDirector:
    """Возвращает opener с безопасными redirect и политикой приложения."""
    installed = getattr(urllib.request, "_opener", None)
    if installed is None:
        return _OPENER
    if not isinstance(installed, urllib.request.OpenerDirector):
        return _OPENER
    opener = urllib.request.OpenerDirector()
    opener.addheaders = list(getattr(installed, "addheaders", ()))
    handlers = getattr(installed, "handlers", ())
    for handler in handlers:
        if isinstance(handler, urllib.request.BaseHandler):
            opener.add_handler(_clone_handler_with_safe_redirect(handler))
    return opener


def _open_url(
    req: urllib.request.Request, *, timeout: float | None = None
) -> object:
    """Открывает URL настроенным opener с безопасными redirect."""
    installed = getattr(urllib.request, "_opener", None)
    if installed is not None and not isinstance(
        installed, urllib.request.OpenerDirector
    ):
        return installed.open(req, timeout=timeout)
    return _opener_for_request().open(req, timeout=timeout)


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

        start = time.monotonic()
        try:
            with _open_url(req, timeout=timeout) as resp:  # type: ignore[attr-defined]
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
