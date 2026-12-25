"""
chutils.http.streaming — Модуль для поддержки HTTP-стриминга (SSE/Chunked) и WebSockets.
"""  # chutils: ignore[CodeDecompositionRule]

from __future__ import annotations

import asyncio
import random
import time
from collections.abc import AsyncIterator, Callable, Iterable, Iterator
from dataclasses import dataclass
from types import TracebackType
from typing import Any, Self, cast

import httpx  # chutils: ignore[ChutilsIntegrationRule]

from chutils.env import is_package_installed, require_dependency


@dataclass
class ServerSentEvent:
    """Представляет собой отдельное событие Server-Sent Events (SSE)."""

    id: str | None = None
    event: str | None = None
    data: str = ""
    retry: int | None = None
    raw: str = ""


def default_backoff(
    base_delay: float = 1.0,
    max_delay: float = 60.0,
    factor: float = 2.0,
) -> Iterator[float]:
    """Генератор экспоненциального бэкоффа с джиттером.

    Args:
        base_delay: Начальная задержка в секундах.
        max_delay: Максимальная задержка в секундах.
        factor: Множитель экспоненциального роста.

    Returns:
        Итератор с функциями задержки в секундах.
    """
    delay = base_delay
    while True:
        # Full Jitter
        jittered_delay = random.uniform(0, min(max_delay, delay))
        yield jittered_delay
        delay *= factor


# ─── Проверка зависимостей ───────────────────────────────────────────────────


def _check_websockets() -> None:
    """Проверяет наличие установленной библиотеки websockets."""
    require_dependency(
        "websockets",
        available=is_package_installed("websockets")
        and is_package_installed("websockets.sync.client"),
        message=(
            "Для работы с WebSockets необходимо установить chutils[websockets].\n"
            "Вы можете установить ее с помощью: pip install chutils[websockets] или uv add websockets"
        ),
        hint="Установите ее: pip install chutils[websockets] или uv add websockets",
    )


# ─── Общая стратегия переподключения ─────────────────────────────────────────


def _make_reconnect_iterator(
    strategy: Iterable[float] | Callable[[], Iterable[float]] | None,
) -> Iterator[float]:
    """Создаёт итератор задержек переподключения из стратегии.

    Args:
        strategy: Итерируемая стратегия задержек, фабрика стратегии или None.

    Returns:
        Итератор задержек в секундах.
    """
    if strategy is None:
        return default_backoff()
    if callable(strategy):
        return iter(strategy())
    return iter(strategy)


class _ReconnectPolicy:
    """Управляет итератором задержек переподключения.

    Args:
        strategy: Итерируемая стратегия задержек, фабрика стратегии или None.
    """

    def __init__(
        self,
        strategy: Iterable[float] | Callable[[], Iterable[float]] | None,
    ) -> None:
        """Инициализирует политику переподключения.

        Args:
            strategy: Итерируемая стратегия задержек, фабрика стратегии или None.
        """
        self._strategy = strategy
        self._delay_iter: Iterator[float] | None = None

    def reset(self) -> None:
        """Сбрасывает итератор задержек согласно исходной стратегии."""
        self._delay_iter = _make_reconnect_iterator(self._strategy)

    def reset_if_needed(self) -> None:
        """Инициализирует итератор задержек, если он ещё не создан."""
        if self._delay_iter is None:
            self.reset()

    def next_delay(self, exc: Exception) -> float:
        """Возвращает задержку перед следующим переподключением.

        Args:
            exc: Исключение, вызвавшее переподключение.

        Returns:
            Задержка в секундах.

        Raises:
            Exception: Исходное исключение при исчерпании стратегии.
        """
        self.reset_if_needed()
        assert self._delay_iter is not None
        try:
            return next(self._delay_iter)
        except StopIteration:
            raise exc


# ─── Парсер SSE ──────────────────────────────────────────────────────────────


class SSEParser:
    """Парсер для Server-Sent Events."""

    def __init__(self) -> None:
        self.current_id: str | None = None
        self.current_event: str | None = None
        self.current_data: list[str] = []
        self.current_retry: int | None = None
        self.current_lines: list[str] = []

    def feed_line(self, line: str) -> ServerSentEvent | None:
        """Передает очередную строку в парсер SSE.

        Args:
            line: Входная строка данных SSE.

        Returns:
            Завершенное событие ServerSentEvent или None.
        """
        self.current_lines.append(line)
        if not line.strip():
            if (
                not self.current_data
                and not self.current_id
                and not self.current_event
                and not self.current_retry
            ):
                raw = "\n".join(self.current_lines)
                self.current_lines = []
                return ServerSentEvent(raw=raw)

            data = "\n".join(self.current_data)
            raw = "\n".join(self.current_lines)
            event = ServerSentEvent(
                id=self.current_id,
                event=self.current_event,
                data=data,
                retry=self.current_retry,
                raw=raw,
            )
            self.current_id = None
            self.current_event = None
            self.current_data = []
            self.current_retry = None
            self.current_lines = []
            return event

        if line.startswith(":"):
            return None

        if ":" in line:
            field, value = line.split(":", 1)
            value = value.lstrip()
        else:
            field = line
            value = ""

        if field == "data":
            self.current_data.append(value)
        elif field == "id":
            self.current_id = value
        elif field == "event":
            self.current_event = value
        elif field == "retry":
            try:
                self.current_retry = int(value)
            except ValueError:
                pass
        return None


def _process_sse_line(
    parser: SSEParser,
    line: str | bytes,
    filter_heartbeats: bool,
) -> ServerSentEvent | None:
    """Декодирует строку SSE, применяет фильтр heartbeat и парсит событие.

    Args:
        parser: Экземпляр парсера SSE.
        line: Строка или байты, полученные из потока.
        filter_heartbeats: Игнорировать ли комментарии и пустые события.

    Returns:
        Готовое событие ServerSentEvent или None.
    """
    if isinstance(line, bytes):
        line = line.decode("utf-8")

    if filter_heartbeats and line.startswith(":"):
        return None

    event = parser.feed_line(line)
    if event is None:
        return None
    is_empty = not event.data and not event.id and not event.event
    if filter_heartbeats and is_empty:
        return None
    return event


# ─── SSE-транспорты ──────────────────────────────────────────────────────────


class _BaseSSETransport:
    """Общая конфигурация sync/async SSE-транспортов.

    Args:
        timeout: Таймаут httpx-клиента в секундах.
    """

    def __init__(self, timeout: float | None) -> None:
        """Инициализирует общие поля транспорта.

        Args:
            timeout: Таймаут httpx-клиента в секундах.
        """
        self.timeout = timeout
        self._client: Any = None

    @property
    def client(self) -> Any:
        """Текущий httpx-клиент транспорта (или None)."""
        return self._client


class _AsyncSSETransport(_BaseSSETransport):
    """Асинхронный транспорт SSE поверх httpx.AsyncClient.

    Args:
        timeout: Таймаут httpx-клиента в секундах.
    """

    async def __aenter__(self) -> Self:
        """Открывает httpx-клиент.

        Returns:
            Сам транспорт.
        """
        self._client = httpx.AsyncClient(timeout=self.timeout)
        await self._client.__aenter__()
        return self

    async def __aexit__(
        self,
        exc_type: type[BaseException] | None,
        exc_val: BaseException | None,
        exc_tb: TracebackType | None,
    ) -> None:
        """Закрывает httpx-клиент."""
        if self._client:
            await self._client.__aexit__(exc_type, exc_val, exc_tb)
            self._client = None

    async def stream_lines(
        self,
        url: str,
        headers: dict[str, str],
        on_open: Callable[[], None] | None = None,
    ) -> AsyncIterator[str | bytes]:
        """Открывает SSE-поток и возвращает строки ответа.

        Args:
            url: URL SSE-потока.
            headers: Заголовки запроса.
            on_open: Необязательный колбэк после успешного открытия потока.

        Yields:
            Строки ответа от сервера.

        Raises:
            httpx.HTTPError: При ошибке HTTP-запроса.
        """
        created = False
        if self._client is None:
            self._client = httpx.AsyncClient(timeout=self.timeout)
            await self._client.__aenter__()
            created = True
        try:
            async with self._client.stream("GET", url, headers=headers) as response:
                response.raise_for_status()
                if on_open is not None:
                    on_open()
                async for line in response.aiter_lines():
                    yield line
        finally:
            if created and self._client is not None:
                await self._client.__aexit__(None, None, None)
                self._client = None


class _SyncSSETransport(_BaseSSETransport):
    """Синхронный транспорт SSE поверх httpx.Client.

    Args:
        timeout: Таймаут httpx-клиента в секундах.
    """

    def __enter__(self) -> Self:
        """Открывает httpx-клиент.

        Returns:
            Сам транспорт.
        """
        self._client = httpx.Client(timeout=self.timeout)
        self._client.__enter__()
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc_val: BaseException | None,
        exc_tb: TracebackType | None,
    ) -> None:
        """Закрывает httpx-клиент."""
        if self._client:
            self._client.__exit__(exc_type, exc_val, exc_tb)
            self._client = None

    def stream_lines(
        self,
        url: str,
        headers: dict[str, str],
        on_open: Callable[[], None] | None = None,
    ) -> Iterator[str | bytes]:
        """Открывает SSE-поток и возвращает строки ответа.

        Args:
            url: URL SSE-потока.
            headers: Заголовки запроса.
            on_open: Необязательный колбэк после успешного открытия потока.

        Yields:
            Строки ответа от сервера.

        Raises:
            httpx.HTTPError: При ошибке HTTP-запроса.
        """
        created = False
        if self._client is None:
            self._client = httpx.Client(timeout=self.timeout)
            self._client.__enter__()
            created = True
        try:
            with self._client.stream("GET", url, headers=headers) as response:
                response.raise_for_status()
                if on_open is not None:
                    on_open()
                yield from response.iter_lines()
        finally:
            if created and self._client is not None:
                self._client.__exit__(None, None, None)
                self._client = None


# ─── Базовый SSE-клиент ──────────────────────────────────────────────────────


class _BaseStreamingClient:
    """Общая конфигурация и reconnect-логика streaming-клиентов.

    Args:
        url: URL потока.
        headers: Заголовки запроса.
        filter_heartbeats: Фильтровать ли heartbeat-сообщения.
        reconnect_strategy: Итерируемая стратегия задержек, фабрика или None.
    """

    def __init__(
        self,
        url: str,
        headers: dict[str, str] | None = None,
        filter_heartbeats: bool = True,
        reconnect_strategy: Iterable[float]
        | Callable[[], Iterable[float]]
        | None = None,
    ) -> None:
        """Инициализирует общие поля streaming-клиента.

        Args:
            url: URL потока.
            headers: Заголовки запроса.
            filter_heartbeats: Фильтровать ли heartbeat-сообщения.
            reconnect_strategy: Итерируемая стратегия задержек, фабрика или None.
        """
        self.url = url
        self.headers = headers or {}
        self.filter_heartbeats = filter_heartbeats
        self._reconnect_strategy_input = reconnect_strategy
        self._reconnect = _ReconnectPolicy(reconnect_strategy)

    def _create_transport(self) -> Any:
        """Создаёт транспорт клиента.

        Returns:
            Экземпляр асинхронного или синхронного транспорта.

        Raises:
            NotImplementedError: Всегда, если не переопределён в подклассе.
        """
        raise NotImplementedError

    def _reset_default_backoff(self) -> None:
        """Сбрасывает стратегию по умолчанию после успешного открытия потока."""
        if self._reconnect_strategy_input is None:
            self._reconnect.reset()

    def _reset_reconnect_strategy(self) -> None:
        """Сбрасывает итератор стратегии переподключения."""
        self._reconnect.reset()

    def _next_reconnect_delay(self, exc: Exception) -> float:
        """Возвращает следующую задержку переподключения.

        Args:
            exc: Исключение, вызвавшее переподключение.

        Returns:
            Задержка в секундах.

        Raises:
            Exception: Исходное исключение при исчерпании стратегии.
        """
        return self._reconnect.next_delay(exc)


class _BaseSSEClient(_BaseStreamingClient):
    """Общая конфигурация и reconnect-логика SSE-клиентов.

    Args:
        url: URL SSE-потока.
        headers: Заголовки запроса.
        timeout: Таймаут HTTP-клиента в секундах.
        filter_heartbeats: Фильтровать ли комментарии и пустые события.
        reconnect_strategy: Итерируемая стратегия задержек, фабрика или None.
    """

    def __init__(
        self,
        url: str,
        headers: dict[str, str] | None = None,
        timeout: float | None = None,
        filter_heartbeats: bool = True,
        reconnect_strategy: Iterable[float]
        | Callable[[], Iterable[float]]
        | None = None,
    ) -> None:
        """Инициализирует общую часть SSE-клиента.

        Args:
            url: URL SSE-потока.
            headers: Заголовки запроса.
            timeout: Таймаут HTTP-клиента в секундах.
            filter_heartbeats: Фильтровать ли комментарии и пустые события.
            reconnect_strategy: Итерируемая стратегия задержек, фабрика или None.
        """
        super().__init__(url, headers, filter_heartbeats, reconnect_strategy)
        self.timeout = timeout
        self._transport: Any = self._create_transport()

    @property
    def _client(self) -> Any:
        """Текущий httpx-клиент транспорта (для обратной совместимости)."""
        return self._transport.client


class AsyncEventStreamClient(_BaseSSEClient):
    """Асинхронный клиент для HTTP Streaming и SSE."""

    def _create_transport(self) -> _AsyncSSETransport:
        """Создаёт асинхронный SSE-транспорт.

        Returns:
            Экземпляр _AsyncSSETransport.
        """
        return _AsyncSSETransport(self.timeout)

    async def __aenter__(self) -> Self:
        """Открывает HTTP-клиент для потокового чтения."""
        await self._transport.__aenter__()
        return self

    async def __aexit__(
        self,
        exc_type: type[BaseException] | None,
        exc_val: BaseException | None,
        exc_tb: TracebackType | None,
    ) -> None:
        """Закрывает HTTP-клиент."""
        await self._transport.__aexit__(exc_type, exc_val, exc_tb)

    async def __aiter__(self) -> AsyncIterator[ServerSentEvent]:
        """Асинхронно итерирует события SSE с автопереподключением."""
        self._reconnect.reset()
        parser = SSEParser()

        iterator: Any = None
        while True:
            try:
                if iterator is None:
                    iterator = self._transport.stream_lines(
                        self.url,
                        self.headers,
                        on_open=self._reset_default_backoff,
                    )
                line = await iterator.__anext__()
            except StopAsyncIteration:
                return
            except Exception as exc:
                iterator = None
                delay = self._reconnect.next_delay(exc)
                await asyncio.sleep(delay)
                continue
            event = _process_sse_line(parser, line, self.filter_heartbeats)
            if event is not None:
                yield event


class EventStreamClient(_BaseSSEClient):
    """Синхронный клиент-обертка для HTTP Streaming и SSE."""

    def _create_transport(self) -> _SyncSSETransport:
        """Создаёт синхронный SSE-транспорт.

        Returns:
            Экземпляр _SyncSSETransport.
        """
        return _SyncSSETransport(self.timeout)

    def __enter__(self) -> Self:
        """Открывает HTTP-клиент для потокового чтения."""
        self._transport.__enter__()
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc_val: BaseException | None,
        exc_tb: TracebackType | None,
    ) -> None:
        """Закрывает HTTP-клиент."""
        self._transport.__exit__(exc_type, exc_val, exc_tb)

    def __iter__(self) -> Iterator[ServerSentEvent]:
        """Итерирует события SSE с автопереподключением."""
        self._reconnect.reset()
        parser = SSEParser()

        iterator: Any = None
        while True:
            try:
                if iterator is None:
                    iterator = iter(
                        self._transport.stream_lines(
                            self.url,
                            self.headers,
                            on_open=self._reset_default_backoff,
                        )
                    )
                line = next(iterator)
            except StopIteration:
                return
            except Exception as exc:
                iterator = None
                delay = self._reconnect.next_delay(exc)
                time.sleep(delay)
                continue
            event = _process_sse_line(parser, line, self.filter_heartbeats)
            if event is not None:
                yield event


# ─── WebSocket-транспорты ────────────────────────────────────────────────────


class _BaseWebSocketTransport:
    """Общая конфигурация sync/async WebSocket-транспортов.

    Args:
        url: URL WebSocket-соединения.
        headers: Дополнительные заголовки рукопожатия.
    """

    def __init__(self, url: str, headers: dict[str, str]) -> None:
        """Инициализирует общие поля транспорта.

        Args:
            url: URL WebSocket-соединения.
            headers: Дополнительные заголовки рукопожатия.
        """
        self.url = url
        self.headers = headers
        self._websocket: Any = None

    @property
    def websocket(self) -> Any:
        """Текущее WebSocket-соединение (или None)."""
        return self._websocket

    @property
    def is_connected(self) -> bool:
        """Возвращает True, если WebSocket-соединение установлено."""
        return self._websocket is not None


class _AsyncWebSocketTransport(_BaseWebSocketTransport):
    """Асинхронный транспорт WebSocket поверх библиотеки websockets.

    Args:
        url: URL WebSocket-соединения.
        headers: Дополнительные заголовки рукопожатия.
    """

    async def connect(self) -> None:
        """Устанавливает WebSocket-соединение."""
        import websockets

        self._websocket = await websockets.connect(
            self.url, extra_headers=self.headers
        )

    async def close(self, *, suppress_errors: bool = False) -> None:
        """Закрывает WebSocket-соединение.

        Args:
            suppress_errors: Если True, ошибки закрытия игнорируются.
        """
        websocket = self._websocket
        if websocket is None:
            return
        try:
            await websocket.close()
        except Exception:
            if not suppress_errors:
                raise
        self._websocket = None

    async def send(self, message: str | bytes) -> None:
        """Отправляет сообщение через WebSocket.

        Args:
            message: Текст или бинарные данные.
        """
        assert self._websocket is not None
        await self._websocket.send(message)

    async def recv(self) -> str | bytes:
        """Принимает сообщение из WebSocket.

        Returns:
            Принятое текстовое или бинарное сообщение.
        """
        assert self._websocket is not None
        return cast(str | bytes, await self._websocket.recv())


class _SyncWebSocketTransport(_BaseWebSocketTransport):
    """Синхронный транспорт WebSocket поверх websockets.sync.client.

    Args:
        url: URL WebSocket-соединения.
        headers: Дополнительные заголовки рукопожатия.
    """

    def connect(self) -> None:
        """Устанавливает WebSocket-соединение."""
        import websockets.sync.client

        self._websocket = websockets.sync.client.connect(
            self.url, additional_headers=self.headers
        )

    def close(self, *, suppress_errors: bool = False) -> None:
        """Закрывает WebSocket-соединение.

        Args:
            suppress_errors: Если True, ошибки закрытия игнорируются.
        """
        websocket = self._websocket
        if websocket is None:
            return
        try:
            websocket.close()
        except Exception:
            if not suppress_errors:
                raise
        self._websocket = None

    def send(self, message: str | bytes) -> None:
        """Отправляет сообщение через WebSocket.

        Args:
            message: Текст или бинарные данные.
        """
        assert self._websocket is not None
        self._websocket.send(message)

    def recv(self) -> str | bytes:
        """Принимает сообщение из WebSocket.

        Returns:
            Принятое текстовое или бинарное сообщение.
        """
        assert self._websocket is not None
        result: str | bytes = self._websocket.recv()
        return result


# ─── Базовый WebSocket-клиент ────────────────────────────────────────────────


class _BaseWebSocketClient(_BaseStreamingClient):
    """Общая конфигурация и reconnect-логика WebSocket-клиентов.

    Args:
        url: URL WebSocket-соединения.
        headers: Дополнительные заголовки рукопожатия.
        filter_heartbeats: Игнорировать ли пустые сообщения.
        reconnect_strategy: Итерируемая стратегия задержек, фабрика или None.
    """

    def __init__(
        self,
        url: str,
        headers: dict[str, str] | None = None,
        filter_heartbeats: bool = True,
        reconnect_strategy: Iterable[float]
        | Callable[[], Iterable[float]]
        | None = None,
    ) -> None:
        """Инициализирует общую часть WebSocket-клиента.

        Args:
            url: URL WebSocket-соединения.
            headers: Дополнительные заголовки рукопожатия.
            filter_heartbeats: Игнорировать ли пустые сообщения.
            reconnect_strategy: Итерируемая стратегия задержек, фабрика или None.
        """
        _check_websockets()
        super().__init__(url, headers, filter_heartbeats, reconnect_strategy)
        self._transport: Any = self._create_transport()

    @property
    def _websocket(self) -> Any:
        """Текущее WebSocket-соединение транспорта (для обратной совместимости)."""
        return self._transport.websocket

    def _is_heartbeat(self, message: str | bytes) -> bool:
        """Проверяет, является ли сообщение heartbeat-маркером.

        Args:
            message: Полученное сообщение.

        Returns:
            True для пустой строки или пустых байтов.
        """
        return message == "" or message == b""

    def _accept_message(self, message: str | bytes) -> bool:
        """Проверяет, нужно ли вернуть полученное сообщение клиенту.

        Args:
            message: Полученное сообщение.

        Returns:
            False для отфильтрованного heartbeat, иначе True.
        """
        if self.filter_heartbeats and self._is_heartbeat(message):
            return False
        if self._reconnect_strategy_input is None:
            self._reconnect.reset()
        return True


class AsyncWebSocketClient(_BaseWebSocketClient):
    """Асинхронный клиент для WebSockets."""

    def _create_transport(self) -> _AsyncWebSocketTransport:
        """Создаёт асинхронный WebSocket-транспорт.

        Returns:
            Экземпляр _AsyncWebSocketTransport.
        """
        return _AsyncWebSocketTransport(self.url, self.headers)

    async def connect(self) -> None:
        """Устанавливает асинхронное соединение по WebSocket."""
        await self._transport.connect()
        self._reconnect.reset_if_needed()

    async def __aenter__(self) -> Self:
        """Устанавливает соединение при входе в контекстный менеджер."""
        await self.connect()
        return self

    async def __aexit__(
        self,
        exc_type: type[BaseException] | None,
        exc_val: BaseException | None,
        exc_tb: TracebackType | None,
    ) -> None:
        """Закрывает WebSocket-соединение."""
        await self._transport.close()

    async def send(self, message: str | bytes) -> None:
        """Отправляет текстовое или бинарное сообщение через WebSocket.

        Args:
            message: Сообщение для отправки.
        """
        import websockets.exceptions

        while True:
            try:
                if not self._transport.is_connected:
                    await self.connect()
                await self._transport.send(message)
                return
            except (websockets.exceptions.ConnectionClosed, OSError) as exc:
                await self._handle_reconnect(exc)

    async def recv(self) -> str | bytes:
        """Принимает текстовое или бинарное сообщение из WebSocket.

        Returns:
            Принятое сообщение.
        """
        import websockets.exceptions

        while True:
            try:
                if not self._transport.is_connected:
                    await self.connect()
                msg = await self._transport.recv()
                if not self._accept_message(msg):
                    continue
                return cast(str | bytes, msg)
            except (websockets.exceptions.ConnectionClosed, OSError) as exc:
                await self._handle_reconnect(exc)

    async def _handle_reconnect(self, exc: Exception) -> None:
        """Ожидает задержку и переподключается после разрыва.

        Args:
            exc: Исключение, вызвавшее переподключение.
        """
        delay = self._next_reconnect_delay(exc)
        await asyncio.sleep(delay)
        await self._transport.close(suppress_errors=True)
        await self.connect()

    def __aiter__(self) -> AsyncIterator[str | bytes]:
        """Возвращает асинхронный итератор сообщений WebSocket."""
        return self

    async def __anext__(self) -> str | bytes:
        """Возвращает следующее сообщение или завершает итерацию."""
        try:
            return await self.recv()
        except Exception as exc:
            raise StopAsyncIteration from exc


class WebSocketClient(_BaseWebSocketClient):
    """Синхронный клиент-обертка для WebSockets."""

    def _create_transport(self) -> _SyncWebSocketTransport:
        """Создаёт синхронный WebSocket-транспорт.

        Returns:
            Экземпляр _SyncWebSocketTransport.
        """
        return _SyncWebSocketTransport(self.url, self.headers)

    def connect(self) -> None:
        """Устанавливает синхронное соединение по WebSocket."""
        self._transport.connect()
        self._reconnect.reset_if_needed()

    def __enter__(self) -> Self:
        """Устанавливает соединение при входе в контекстный менеджер."""
        self.connect()
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc_val: BaseException | None,
        exc_tb: TracebackType | None,
    ) -> None:
        """Закрывает WebSocket-соединение."""
        self._transport.close()

    def send(self, message: str | bytes) -> None:
        """Отправляет текстовое или бинарное сообщение через WebSocket.

        Args:
            message: Сообщение для отправки.
        """
        import websockets.exceptions

        while True:
            try:
                if not self._transport.is_connected:
                    self.connect()
                self._transport.send(message)
                return
            except (websockets.exceptions.ConnectionClosed, OSError) as exc:
                self._handle_reconnect(exc)

    def recv(self) -> str | bytes:
        """Принимает текстовое или бинарное сообщение из WebSocket.

        Returns:
            Принятое сообщение.
        """
        import websockets.exceptions

        while True:
            try:
                if not self._transport.is_connected:
                    self.connect()
                msg = self._transport.recv()
                if not self._accept_message(msg):
                    continue
                return cast(str | bytes, msg)
            except (websockets.exceptions.ConnectionClosed, OSError) as exc:
                self._handle_reconnect(exc)

    def _handle_reconnect(self, exc: Exception) -> None:
        """Ожидает задержку и переподключается после разрыва.

        Args:
            exc: Исключение, вызвавшее переподключение.
        """
        delay = self._next_reconnect_delay(exc)
        time.sleep(delay)
        self._transport.close(suppress_errors=True)
        self.connect()

    def __iter__(self) -> Iterator[str | bytes]:
        """Возвращает синхронный итератор сообщений WebSocket."""
        return self

    def __next__(self) -> str | bytes:
        """Возвращает следующее сообщение или завершает итерацию."""
        try:
            return self.recv()
        except Exception as exc:
            raise StopIteration from exc
