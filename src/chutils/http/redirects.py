"""
Хелперы безопасной обработки HTTP redirect для встроенных транспортов.

Содержит проверку origin, построение заголовков следующего запроса и
определение фактического URL отправки по правилам httpx.
"""

from __future__ import annotations

from typing import Any
from urllib.parse import urljoin

from .orchestration import is_same_origin, merge_headers
from .response import CaseInsensitiveHeaders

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
) -> tuple[str, object | None, bytes | None, bool]:
    """Возвращает метод, тело и признак удаления тела при redirect."""
    if status_code == 303 and method != "HEAD":
        return "GET", None, None, True
    if status_code == 301 and method == "POST":
        return "GET", None, None, True
    if status_code == 302 and method != "HEAD":
        return "GET", None, None, True
    return method, json_data, content, False


def _next_redirect_step(
    raw: Any,
    method: str,
    json_data: object | None,
    content: bytes | None,
    redirects: int,
    *,
    follow_redirects: bool,
) -> tuple[str, str, object | None, bytes | None, bool] | None:
    """Возвращает параметры следующего запроса при redirect или None."""
    if not follow_redirects:
        return None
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
    next_method, next_json, next_content, body_dropped = (
        _redirect_method_and_body(status_code, method, json_data, content)
    )
    return next_url, next_method, next_json, next_content, body_dropped


def _headers_for_redirect(
    default_headers: dict[str, str],
    explicit_headers: dict[str, str],
    base_url: str,
    next_url: str,
    *,
    protected_names: frozenset[str],
    origin_url: str | None = None,
    suppress_sensitive: bool = False,
    drop_cookie: bool = False,
    body_dropped: bool = False,
) -> dict[str, str]:
    """Формирует заголовки redirect с учётом origin, cookie jar и тела."""
    merged = merge_headers(
        default_headers, explicit_headers, base_url=base_url, url=next_url
    )
    filtered = CaseInsensitiveHeaders(merged)
    blocked: set[str] = set()
    if not is_same_origin(base_url, next_url):
        blocked.update(name.lower() for name in default_headers)
        blocked.update(protected_names)
        blocked.add("host")
    sensitive_origin = base_url if origin_url is None else origin_url
    if suppress_sensitive or not is_same_origin(sensitive_origin, next_url):
        blocked.update(_SENSITIVE_REDIRECT_HEADERS)
        blocked.add("host")
    if blocked:
        for name in list(filtered):
            if name.lower() in blocked:
                del filtered[name]
    if drop_cookie:
        filtered.pop("cookie", None)
    if body_dropped:
        for name in ("content-length", "transfer-encoding", "content-type"):
            filtered.pop(name, None)
    return dict(filtered)


def _client_allows_redirects(client: Any) -> bool:
    """Проверяет, разрешил ли клиент автоматическое следование redirect."""
    return getattr(client, "follow_redirects", False) is True


def _client_has_cookies(client: Any) -> bool:
    """Проверяет, есть ли у httpx-клиента обновлённый cookie jar."""
    try:
        cookies = getattr(client, "cookies", None)
        return cookies is not None and len(cookies) > 0
    except Exception:
        return False


def _response_sets_cookie(raw: Any) -> bool:
    """Проверяет, установил ли ответ cookie."""
    raw_headers = getattr(raw, "headers", None)
    if raw_headers is None or not hasattr(raw_headers, "get"):
        return False
    return raw_headers.get("set-cookie") is not None
