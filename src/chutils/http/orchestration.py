"""
Общие хелперы оркестрации HTTP-запросов для chutils.http.

Содержит построение URL, слияние заголовков, кодирование тела запроса и
выполнение попытки через ResiliencePolicy с возвратом последнего HTTP-ответа
после исчерпания ретраев.
"""

from __future__ import annotations

import inspect
import threading
import warnings
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, cast
from urllib.parse import urlsplit

from .response import (
    CaseInsensitiveHeaders,
    HttpResponse,
    _extract_status_code,
    _mask_headers,
)

if TYPE_CHECKING:
    from .resilience import ResiliencePolicy


@dataclass(frozen=True)
class PreparedRequest:
    """Нормализованные параметры HTTP-запроса для транспорта и логирования."""

    method: str
    url: str
    headers: dict[str, str]
    json_data: object | None
    data: bytes | str | None
    timeout: float | None


class AttemptTracker:
    """Хранит ответ и исключение только последней запущенной попытки.

    Каждая попытка получает токен через ``begin_attempt``. Завершившаяся позже
    отброшенная попытка не может перезаписать состояние более новой попытки:
    её запись отклоняется по несовпадению токена.
    """

    __slots__ = ("_lock", "_token", "last_response", "retry_exception")

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._token = 0
        self.last_response: HttpResponse | None = None
        self.retry_exception: Exception | None = None

    def begin_attempt(self) -> int:
        """Начинает новую попытку и сбрасывает состояние предыдущей.

        Returns:
            Токен текущей попытки.
        """
        with self._lock:
            self._token += 1
            self.last_response = None
            self.retry_exception = None
            return self._token

    def record(
        self, response: HttpResponse, *, token: int | None = None
    ) -> HttpResponse:
        """Запоминает последний ответ и возвращает его.

        Args:
            response: Полученный HTTP-ответ.
            token: Токен попытки. Если передан и устарел, запись игнорируется.

        Returns:
            Тот же HTTP-ответ для удобства дальнейшего использования.
        """
        with self._lock:
            if token is None or token == self._token:
                self.last_response = response
        return response

    def record_retry_exception(
        self, exc: Exception, *, token: int | None = None
    ) -> None:
        """Запоминает исключение повтора для текущей попытки.

        Args:
            exc: Исключение, созданное для retryable-статуса.
            token: Токен попытки. Если передан и устарел, запись игнорируется.
        """
        with self._lock:
            if token is None or token == self._token:
                self.retry_exception = exc

    def resolve_exhausted(self, exc: Exception) -> HttpResponse | None:
        """Возвращает последний ответ, если ретраи исчерпаны по его статусу.

        Args:
            exc: Исключение, прервавшее выполнение политики.

        Returns:
            Последний HttpResponse или None, если исключение не относится к нему.
        """
        with self._lock:
            if self.last_response is not None and self.retry_exception is exc:
                return self.last_response
            return None


def build_url(base_url: str, path: str) -> str:
    """Строит полный URL из базового адреса и пути.

    Args:
        base_url: Базовый URL-префикс.
        path: Путь или абсолютный URL.

    Returns:
        Полный URL.
    """
    if path.startswith(("http://", "https://")):
        return path
    return base_url + "/" + path.lstrip("/") if base_url else path


_DEFAULT_PORTS: dict[str, int] = {"http": 80, "https": 443}


def _origin_of(url: str) -> tuple[str, str, int | None] | None:
    """Возвращает нормализованный origin URL: схему, хост и эффективный порт.

    Args:
        url: URL для разбора.

    Returns:
        Кортеж (схема, хост, порт) или None, если URL не содержит origin.
    """
    parts = urlsplit(url)
    scheme = parts.scheme.lower()
    host = parts.hostname
    if not scheme or host is None:
        return None
    try:
        port = parts.port
    except ValueError:
        return None
    if port is None:
        port = _DEFAULT_PORTS.get(scheme)
    return scheme, host.lower(), port


def is_same_origin(base_url: str, url: str) -> bool:
    """Проверяет, что URL относится к тому же origin, что базовый URL.

    Относительный URL считается относящимся к origin базового URL, только если
    у базового URL этот origin задан. Регистр имени хоста и явный стандартный
    порт не влияют на результат.

    Args:
        base_url: Базовый URL клиента или транспорта.
        url: Проверяемый URL (абсолютный или относительный).

    Returns:
        True, если origin совпадает и базовый URL содержит origin.
    """
    base_origin = _origin_of(base_url)
    if base_origin is None:
        return False
    target = urlsplit(url)
    if not target.scheme and not target.netloc:
        return True
    target_origin = _origin_of(url)
    return target_origin is not None and base_origin == target_origin


class ScopedHeaders(dict[str, str]):
    """Словарь заголовков с именами, пришедшими из ``default_headers``."""

    __slots__ = ("default_header_names",)

    def __init__(
        self,
        data: dict[str, str],
        *,
        default_header_names: frozenset[str] = frozenset(),
    ) -> None:
        super().__init__(data)
        self.default_header_names = default_header_names


def merge_headers(
    default_headers: dict[str, str],
    headers: dict[str, str] | None,
    *,
    base_url: str = "",
    url: str | None = None,
) -> dict[str, str]:
    """Объединяет заголовки по умолчанию с заголовками конкретного запроса.

    Если переданы ``base_url`` и ``url`` и origin не совпадает, возвращаются
    только явно переданные заголовки запроса. Имена заголовков объединяются
    регистронезависимо. Возвращаемый словарь хранит имена заголовков, значение
    которых пришло из ``default_headers``.

    Args:
        default_headers: Заголовки клиента по умолчанию.
        headers: Дополнительные заголовки запроса.
        base_url: Базовый URL для проверки origin.
        url: URL запроса для проверки origin.

    Returns:
        Новый словарь объединённых заголовков.
    """
    explicit_headers = headers or {}
    if url is not None and not is_same_origin(base_url, url):
        if default_headers and _origin_of(base_url) is None:
            warnings.warn(
                "default_headers не переданы: base_url не задаёт origin. "
                "Передайте нужные заголовки явно в headers запроса.",
                UserWarning,
                stacklevel=2,
            )
        return ScopedHeaders(dict(explicit_headers))
    merged = CaseInsensitiveHeaders(default_headers)
    merged.update(explicit_headers)
    explicit_lower = {name.lower() for name in explicit_headers}
    default_names = frozenset(
        name.lower()
        for name in default_headers
        if name.lower() not in explicit_lower
    )
    return ScopedHeaders(dict(merged), default_header_names=default_names)


def _accepts_transport_request(func: object) -> bool:
    """Проверяет, что callable принимает параметры контракта транспорта.

    Args:
        func: Проверяемый callable (обычно ``obj.request``).

    Returns:
        True, если сигнатура совместима с контрактом chutils.
    """
    if not callable(func):
        return False
    try:
        signature = inspect.signature(func)
    except (TypeError, ValueError):
        return False
    parameters = signature.parameters
    if any(
        parameter.kind is inspect.Parameter.VAR_KEYWORD
        for parameter in parameters.values()
    ):
        return True
    required = {"headers", "json_data", "data", "timeout"}
    return required.issubset(parameters)


def validate_request_body(
    json_data: object | None, data: bytes | str | None
) -> None:
    """Проверяет взаимоисключение json_data и data.

    Args:
        json_data: Данные JSON-тела.
        data: Сырое тело запроса.

    Raises:
        ValueError: Если переданы одновременно json_data и data.
    """
    if json_data is not None and data is not None:
        raise ValueError("Нельзя передавать json_data и data одновременно.")


def encode_request_content(data: bytes | str | None) -> bytes | None:
    """Преобразует тело запроса в bytes.

    Args:
        data: Сырое тело запроса в bytes, str или None.

    Returns:
        Тело запроса в bytes или None.
    """
    if isinstance(data, bytes):
        return data
    if data:
        return data.encode()
    return None


def prepare_request(
    method: str,
    path: str,
    *,
    base_url: str,
    default_headers: dict[str, str],
    headers: dict[str, str] | None,
    json_data: object | None,
    data: bytes | str | None,
    timeout: float | None,
    default_timeout: float | None,
) -> PreparedRequest:
    """Готовит параметры HTTP-запроса для выполнения и логирования.

    Args:
        method: HTTP-метод.
        path: Путь или абсолютный URL.
        base_url: Базовый URL клиента.
        default_headers: Заголовки по умолчанию.
        headers: Дополнительные заголовки запроса.
        json_data: Данные JSON-тела.
        data: Сырое тело запроса.
        timeout: Таймаут конкретного запроса.
        default_timeout: Таймаут клиента по умолчанию.

    Returns:
        Нормализованный PreparedRequest.

    Raises:
        ValueError: Если переданы одновременно json_data и data.
    """
    validate_request_body(json_data, data)
    request_url = build_url(base_url, path)
    return PreparedRequest(
        method=method.upper(),
        url=request_url,
        headers=merge_headers(
            default_headers,
            headers,
            base_url=base_url,
            url=request_url,
        ),
        json_data=json_data,
        data=data,
        timeout=timeout if timeout is not None else default_timeout,
    )


def log_request(
    logger: Any,
    request: PreparedRequest,
    sensitive_headers: frozenset[str],
    *,
    is_async: bool = False,
    include_json_content_type: bool = False,
) -> None:
    """Логирует исходящий HTTP-запрос с маскированием заголовков.

    Args:
        logger: Логгер клиента.
        request: Подготовленный запрос.
        sensitive_headers: Чувствительные заголовки для маскирования.
        is_async: Использовать префикс асинхронного клиента.
        include_json_content_type: Добавлять Content-Type для JSON в лог.
    """
    log_headers = dict(request.headers)
    if include_json_content_type and request.json_data is not None:
        log_headers.setdefault("Content-Type", "application/json")
    prefix = "→ async" if is_async else "→"
    logger.debug(
        "%s %s %s  headers=%s",
        prefix,
        request.method,
        request.url,
        _mask_headers(log_headers, sensitive_headers),
    )


def log_response(
    logger: Any,
    request: PreparedRequest,
    response: HttpResponse,
    *,
    is_async: bool = False,
) -> None:
    """Логирует завершённый HTTP-запрос.

    Args:
        logger: Логгер клиента.
        request: Подготовленный запрос.
        response: Полученный HTTP-ответ.
        is_async: Использовать префикс асинхронного клиента.
    """
    prefix = "← async" if is_async else "←"
    logger.debug(
        "%s %s %s  status=%d  elapsed=%.3fs",
        prefix,
        request.method,
        request.url,
        response.status_code,
        response.elapsed,
    )


def execute_sync_attempt(
    transport: Any,
    request: PreparedRequest,
    tracker: AttemptTracker,
    policy: ResiliencePolicy | None,
) -> HttpResponse:
    """Выполняет одну синхронную попытку через транспорт.

    Args:
        transport: Транспорт с методом request.
        request: Подготовленный запрос.
        tracker: Трекер последнего ответа.
        policy: Политика отказоустойчивости или None.

    Returns:
        Полученный HttpResponse.
    """
    token = tracker.begin_attempt()
    response: HttpResponse = transport.request(
        request.method,
        request.url,
        headers=request.headers,
        json_data=request.json_data,
        data=request.data,
        timeout=request.timeout,
    )
    tracker.record(response, token=token)
    raise_for_retry_status(response, policy, tracker, attempt_token=token)
    return response


async def execute_async_attempt(
    transport: Any,
    request: PreparedRequest,
    tracker: AttemptTracker,
    policy: ResiliencePolicy | None,
) -> HttpResponse:
    """Выполняет одну асинхронную попытку через транспорт.

    Args:
        transport: Асинхронный транспорт с методом request.
        request: Подготовленный запрос.
        tracker: Трекер последнего ответа.
        policy: Политика отказоустойчивости или None.

    Returns:
        Полученный HttpResponse.
    """
    token = tracker.begin_attempt()
    response: HttpResponse = await transport.request(
        request.method,
        request.url,
        headers=request.headers,
        json_data=request.json_data,
        data=request.data,
        timeout=request.timeout,
    )
    tracker.record(response, token=token)
    raise_for_retry_status(response, policy, tracker, attempt_token=token)
    return response


def raise_for_retry_status(
    response: HttpResponse,
    policy: ResiliencePolicy | None,
    tracker: AttemptTracker | None = None,
    *,
    attempt_token: int | None = None,
) -> None:
    """Выбрасывает HttpClientError для статус-кода, требующего повтора.

    Args:
        response: Полученный HTTP-ответ.
        policy: Политика отказоустойчивости или None.
        tracker: Трекер, запоминающий созданное исключение повтора.
        attempt_token: Токен попытки для защиты от записи устаревшей попыткой.

    Raises:
        HttpClientError: Если статус входит в retry_on_status_codes.
    """
    if policy is not None and response.status_code in policy.retry_on_status_codes:
        from chutils.exceptions import HttpClientError

        exc = HttpClientError(
            f"HTTP {response.status_code} для URL: {response.url}",
            status_code=response.status_code,
            url=response.url,
        )
        if tracker is not None:
            tracker.record_retry_exception(exc, token=attempt_token)
        raise exc


def _resolve_exhausted_response(
    tracker: AttemptTracker, exc: Exception
) -> HttpResponse | None:
    """Возвращает последний HTTP-ответ, если ретраи исчерпаны по его статусу.

    Args:
        tracker: Трекер последнего ответа.
        exc: Исключение, прервавшее выполнение политики.

    Returns:
        Последний HttpResponse или None, если исключение не относится к нему.
    """
    return tracker.resolve_exhausted(exc)


def run_with_policy_sync(
    policy: ResiliencePolicy | None,
    attempt: Callable[[], HttpResponse],
    tracker: AttemptTracker,
) -> HttpResponse:
    """Выполняет синхронную попытку с учётом ResiliencePolicy.

    Args:
        policy: Политика отказоустойчивости или None.
        attempt: Функция выполнения одной HTTP-попытки.
        tracker: Трекер последнего полученного ответа.

    Returns:
        Итоговый HTTP-ответ (в том числе последний ответ после ретраев).
    """
    if policy is None:
        return attempt()

    try:
        result = policy.apply_sync(attempt, http_error_extractor=_extract_status_code)
        return cast("HttpResponse", result)
    except Exception as exc:
        last_response = _resolve_exhausted_response(tracker, exc)
        if last_response is None:
            raise
        return last_response


async def run_with_policy_async(
    policy: ResiliencePolicy | None,
    attempt: Callable[[], Awaitable[HttpResponse]],
    tracker: AttemptTracker,
) -> HttpResponse:
    """Выполняет асинхронную попытку с учётом ResiliencePolicy.

    Args:
        policy: Политика отказоустойчивости или None.
        attempt: Фабрика корутины выполнения одной HTTP-попытки.
        tracker: Трекер последнего полученного ответа.

    Returns:
        Итоговый HTTP-ответ (в том числе последний ответ после ретраев).
    """
    if policy is None:
        return await attempt()

    try:
        result = await policy.apply_async(
            attempt, http_error_extractor=_extract_status_code
        )
        return cast("HttpResponse", result)
    except Exception as exc:
        last_response = _resolve_exhausted_response(tracker, exc)
        if last_response is None:
            raise
        return last_response
