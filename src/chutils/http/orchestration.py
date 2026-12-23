"""
Общие хелперы оркестрации HTTP-запросов для chutils.http.

Содержит построение URL, слияние заголовков, кодирование тела запроса и
выполнение попытки через ResiliencePolicy с возвратом последнего HTTP-ответа
после исчерпания ретраев.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from typing import TYPE_CHECKING, cast

if TYPE_CHECKING:
    from .fallback import HttpResponse
    from .resilience import ResiliencePolicy


class AttemptTracker:
    """Хранит последний полученный HTTP-ответ для текущей попытки запроса."""

    __slots__ = ("last_response",)

    def __init__(self) -> None:
        self.last_response: HttpResponse | None = None

    def record(self, response: HttpResponse) -> HttpResponse:
        """Запоминает последний ответ и возвращает его.

        Args:
            response: Полученный HTTP-ответ.

        Returns:
            Тот же HTTP-ответ для удобства дальнейшего использования.
        """
        self.last_response = response
        return response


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


def merge_headers(
    default_headers: dict[str, str], headers: dict[str, str] | None
) -> dict[str, str]:
    """Объединяет заголовки по умолчанию с заголовками конкретного запроса.

    Args:
        default_headers: Заголовки клиента по умолчанию.
        headers: Дополнительные заголовки запроса.

    Returns:
        Новый словарь объединённых заголовков.
    """
    return {**default_headers, **(headers or {})}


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


def raise_for_retry_status(
    response: HttpResponse, policy: ResiliencePolicy | None
) -> None:
    """Выбрасывает HttpClientError для статус-кода, требующего повтора.

    Args:
        response: Полученный HTTP-ответ.
        policy: Политика отказоустойчивости или None.

    Raises:
        HttpClientError: Если статус входит в retry_on_status_codes.
    """
    if policy is not None and response.status_code in policy.retry_on_status_codes:
        from chutils.exceptions import HttpClientError

        raise HttpClientError(
            f"HTTP {response.status_code} для URL: {response.url}",
            status_code=response.status_code,
            url=response.url,
        )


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
    from .fallback import _extract_status_code

    last_response = tracker.last_response
    if (
        last_response is not None
        and _extract_status_code(exc) == last_response.status_code
    ):
        return last_response
    return None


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

    from .fallback import _extract_status_code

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

    from .fallback import _extract_status_code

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
