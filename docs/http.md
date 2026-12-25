# HTTP-клиент, долгоживущие соединения и TLS Impersonation (chutils.http)

Модуль `chutils.http` предоставляет гибкий и мощный HTTP-клиент на базе `httpx`, TLS-клиент для обхода защиты Cloudflare/WAF на базе `curl-cffi`, а также инструменты для работы с долгоживущими соединениями в подмодуле `chutils.http.streaming`:

1. **TLS Client Impersonation (`TLSSession`, `TLSAsyncClient`)**: Эмуляция отпечатков браузеров JA3/JA4/HTTP2 (Chrome, Safari) для обхода Cloudflare/WAF (опциональная установка `chutils[tls]`).
2. **HTTP Streaming и SSE (Server-Sent Events)** (на стандартных зависимостях `httpx`).
3. **WebSockets** (требует опциональной установки `chutils[websockets]`).

---

## Установка

Для использования базового HTTP-клиента и SSE-стриминга:

```bash
pip install "chutils[web]"
```

Для поддержки TLS Client Impersonation (`curl-cffi`):

```bash
pip install "chutils[tls]"
```

Для поддержки WebSockets:

```bash
pip install "chutils[websockets]"
```

---

## TLS Client Impersonation (curl-cffi)

Подмодуль `chutils.http.tls_client` позволяет выполнять HTTP-запросы с полной подменой параметров TLS/JA3/JA4/HTTP2 под реальные браузеры, что позволяет обходить защиту WAF (Cloudflare, Akamai, DataDome) без запуска тяжелых headless-браузеров.

При отсутствии установленной библиотеки `curl-cffi` клиенты по умолчанию (`fallback_to_standard=False`) выбрасывают информативный `OptionalDependencyError`. Автоматический fallback на стандартный HTTP-клиент (`HttpClient` / `AsyncHttpClient`) выполняется только при явном `fallback_to_standard=True`.

### 1. Асинхронный TLS-клиент (`TLSAsyncClient`)

```python
import asyncio
from chutils.http import TLSAsyncClient


async def main():
    # impersonate может быть 'chrome120', 'safari17_0' и др.
    client = TLSAsyncClient(impersonate="chrome120", timeout=15.0)

    # Выполнение GET-запроса
    resp = await client.get("https://tls.peet.ws/api/all")
    print(f"Статус: {resp.status_code}")
    print(f"JA3/JA4 Fingerprint: {resp.text}")

    # Закрытие клиента
    await client.aclose()


if __name__ == "__main__":
    asyncio.run(main())
```

### 2. Синхронная сессия (`TLSSession`)

```python
from chutils.http import TLSSession

with TLSSession(impersonate="chrome120") as session:
    resp = session.get("https://httpbin.org/get")
    print(resp.json())
```

### 3. Интеграция с прокси (`ProxyConfig`, `ProxyPoolProtocol`)

Клиенты `TLSAsyncClient` и `TLSSession` поддерживают передачу как одиночного прокси (`ProxyConfig` или URL-строки), так и пулов прокси через интерфейс `ProxyPoolProtocol`:

```python
from chutils.http import TLSAsyncClient, ProxyConfig

proxy = ProxyConfig(protocol="http", host="1.2.3.4", port=8080, username="user", password="pwd")
client = TLSAsyncClient(proxy=proxy, impersonate="chrome120")
```

При работе с пулом `ProxyPool` из `browser_stealth.proxy`:

```python
from chutils.http import TLSAsyncClient
from browser_stealth.proxy import ProxyPool

pool = ProxyPool.from_urls(["http://user:pass@1.2.3.4:8080"])
client = TLSAsyncClient(proxy_pool=pool, impersonate="chrome120")
```

### 4. Мост браузерных сессий (`from_browser_session`)

Позволяет переносить куки (включая `cf_clearance`) и `User-Agent` из браузера (Playwright, Nodriver, Selenium) напрямую в легковесный TLS-клиент. После прохождения интерактивного челленджа в браузере вся остальная работа может продолжаться на максимальной скорости без накладных расходов браузера:

```python
from chutils.http import TLSAsyncClient, TLSSession

# Асинхронно из Playwright Page или Nodriver Tab:
client = await TLSAsyncClient.from_browser_session(page, impersonate="chrome120")
resp = await client.get("https://api.example.com/protected/data")

# Синхронно из Selenium WebDriver:
session = TLSSession.from_browser_session(driver, impersonate="chrome120")
resp = session.get("https://api.example.com/protected/data")
```

---

## Server-Sent Events (SSE)

Для работы с SSE используются клиенты `AsyncEventStreamClient` (асинхронный) и `EventStreamClient` (синхронный).

### 1. Асинхронный SSE-стриминг (AsyncEventStreamClient)

```python
import asyncio
from chutils.http.streaming import AsyncEventStreamClient


async def main():
    url = "https://api.example.com/events"
    headers = {"Authorization": "Bearer your-token"}

    # filter_heartbeats=True автоматически отфильтровывает пустые строки и комментарии (: keepalive)
    client = AsyncEventStreamClient(url, headers=headers, filter_heartbeats=True)

    async with client:
        async for event in client:
            print(f"ID: {event.id}, Event: {event.event}, Data: {event.data}")


if __name__ == "__main__":
    asyncio.run(main())
```

### 2. Синхронный SSE-стриминг (EventStreamClient)

```python
from chutils.http.streaming import EventStreamClient


def main():
    url = "https://api.example.com/events"
    client = EventStreamClient(url)

    with client:
        for event in client:
            print(f"Event: {event.event}, Data: {event.data}")


if __name__ == "__main__":
    main()
```

---

## WebSockets

Для работы с WebSocket-соединениями используются клиенты `AsyncWebSocketClient` (асинхронный) и `WebSocketClient` (синхронный).

### 1. Асинхронный WebSocket-клиент (AsyncWebSocketClient)

```python
import asyncio
from chutils.http.streaming import AsyncWebSocketClient


async def main():
    url = "ws://echo.websocket.org"

    client = AsyncWebSocketClient(url)
    async with client as ws:
        await ws.send("Привет, WebSocket!")
        response = await ws.recv()
        print(f"Ответ: {response}")

        # Или асинхронное итерирование по входящим сообщениям
        async for message in ws:
            print(f"Получено сообщение: {message}")


if __name__ == "__main__":
    asyncio.run(main())
```

### 2. Синхронный WebSocket-клиент (WebSocketClient)

```python
from chutils.http.streaming import WebSocketClient


def main():
    url = "ws://echo.websocket.org"

    client = WebSocketClient(url)
    with client as ws:
        ws.send("Привет, синхронный WebSocket!")
        response = ws.recv()
        print(f"Ответ: {response}")

        # Также поддерживается синхронное итерирование
        for message in ws:
            print(f"Сообщение: {message}")


if __name__ == "__main__":
    main()
```

---

## Автоматическое переподключение (Auto-Reconnect)

По умолчанию клиенты SSE и WebSocket автоматически переподключаются при обрыве соединения, используя алгоритм
экспоненциальной задержки с добавлением случайного шума (Full Jitter).

Вы можете настроить кастомную стратегию ожидания перед переподключением, передав параметр `reconnect_strategy`.
Логика переподключения и транспортный слой общие для синхронных и асинхронных SSE/WebSocket-клиентов:
задержки рассчитывает `_ReconnectPolicy`, общую конфигурацию и reconnect-хелперы предоставляет `_BaseStreamingClient`,
а работу с `httpx`/`websockets` инкапсулируют sync/async-транспорты на базе `_BaseSSETransport` и `_BaseWebSocketTransport`.
Фильтрация heartbeat и сброс reconnect-стратегии для WebSocket вынесены в `_accept_message`. Публичный API клиентов при этом не меняется. При разрыве соединения SSE-клиент пересоздаёт итератор транспорта и продолжает чтение с тем же парсером событий.

### Пример кастомной стратегии:

```python
from chutils.http.streaming import AsyncWebSocketClient

# Передаем список фиксированных задержек в секундах.
# После 3 попыток (0.1с, 0.5с, 1.0с) клиент пробросит ошибку соединения дальше.
client = AsyncWebSocketClient("ws://example.com/ws", reconnect_strategy=[0.1, 0.5, 1.0])
```

---

## Управление пулом прокси (ProxyPool)

Модуль `chutils.http` включает класс `ProxyPool` для управления списком прокси-серверов с поддержкой ротации (Round-Robin или Random), системных прокси из переменных окружения и периодического обновления по URL:

```python
from chutils.http import ProxyPool

# Статический пул со стратегией Round-Robin
pool = ProxyPool(
    proxies=["http://proxy1:8080", "http://proxy2:8080"],
    strategy="round_robin",
)

proxy_url = pool.get_next()
```

---

## Ротация User-Agent (UserAgentRotator)

Класс `UserAgentRotator` обеспечивает подмену HTTP-заголовка `User-Agent` из готовой базы популярных браузеров:

```python
from chutils.http import UserAgentRotator

rotator = UserAgentRotator()
ua = rotator.get(strategy="random")
```

---

## Базовые HTTP-клиенты и заголовки

Синхронный `HttpClient` и асинхронный `AsyncHttpClient` используют `httpx`, а при его отсутствии `HttpClient`
переходит на `UrllibFallbackClient` (на базе `urllib.request`). Все три клиента принимают параметр `transport`:
это может быть низкоуровневый httpx-транспорт (например, `httpx.MockTransport`) либо реализация протокола
`HttpTransport` (`request` + `close`) или `AsyncHttpTransport` (`async request` + `aclose`) из
`chutils.http.transport`. Встроенные реализации httpx-транспорта — `HttpxSyncTransport` и `HttpxAsyncTransport`.
Ответы представлены классом `HttpResponse`, а заголовки — регистронезависимым словарём `CaseInsensitiveHeaders`
с методами `get`, `pop`, `setdefault`, `update` и `copy` (оба класса доступны из `chutils.http` и
`chutils.http.response`). Транспортный слой urllib вынесен в `UrllibTransport` (`chutils.http.urllib_transport`).
Для обратной совместимости `HttpResponse` и `CaseInsensitiveHeaders` по-прежнему доступны через `chutils.http.fallback`.

Подготовка запроса, маскированное debug-логирование и выполнение попытки с `ResiliencePolicy` вынесены в общие хелперы `chutils.http.orchestration`: `PreparedRequest`, `prepare_request`, `log_request`, `log_response`, `execute_sync_attempt` и `execute_async_attempt`. Все три HTTP-клиента используют этот общий слой.

Проверки `is_http_transport` и `is_async_http_transport` дополнительно сверяют сигнатуру метода `request` с контрактом (`headers`, `json_data`, `data`, `timeout` или `**kwargs`). Одновременная передача `json_data` и `data` отклоняется с `ValueError`. Если `httpx` не установлен, передача низкоуровневого httpx-транспорта в `HttpClient` вызывает `OptionalDependencyError`. Встроенные `HttpxSyncTransport` и `HttpxAsyncTransport` учитывают `base_url` и `default_headers` клиента, а если `timeout` запроса не задан, применяют собственный таймаут транспорта. `default_headers` объединяются с заголовками запроса регистронезависимо и только для того же нормализованного origin, совпадающего с `base_url`: проверка выполняется в `prepare_request` до объединения и дополнительно в транспорте. Origin для фильтрации чувствительных заголовков redirect определяется по фактическому адресу первого запроса (`raw.request.url`), а происхождение `default_headers` проверяется относительно `base_url` транспорта; регистр имени хоста и явный стандартный порт не считают origin другим. Для стороннего origin или отсутствующего `base_url` передаются только явно переданные заголовки запроса; если при этом `default_headers` непустые и `base_url` не задаёт origin, выдаётся `UserWarning` о потере `default_headers`. Заголовки собственных `headers` подставленного httpx-клиента chutils не фильтрует, но redirect строится нативным механизмом httpx: применяется `max_redirects` клиента, обновляется `Host`, cookie берутся из jar, `client.params` и `client.headers` не применяются повторно, а `Authorization` из заголовков клиента удаляется при смене origin. Автоматическое следование redirect в httpx-транспортах выполняется только при `follow_redirects=True` у подставленного клиента; для разового клиента и по умолчанию возвращается 3xx. Дополнительно при переходе на сторонний origin удаляются заголовки из `default_headers` (включая происхождение из `HttpClient`/`AsyncHttpClient`); стандартные чувствительные заголовки клиента (`Authorization`, `Proxy-Authorization`, `Cookie`) фильтруются относительно фактического origin исходного запроса, в том числе при пустом `base_url` транспорта. `client.auth` не применяется повторно на стороннем origin и не восстанавливается при возврате цепочки redirect на исходный origin. `UrllibTransport` использует политику глобального opener, установленного через `urllib.request.install_opener` (включая прокси и ограничения назначения), добавляя к его обработчикам безопасную очистку заголовков redirect. Для 302 и 303 любой метод, кроме `HEAD`, а для 301 только `POST` преобразуются в `GET` с удалением заголовков тела; при 307/308 метод и тело сохраняются. `UrllibTransport` сохраняет заголовки при same-origin redirect и очищает их при смене origin. Хелперы redirect вынесены в `chutils.http.redirects`.

```python
from chutils.http import CaseInsensitiveHeaders

headers = CaseInsensitiveHeaders({"Content-Type": "application/json"})
assert headers.get("content-type") == "application/json"
```

Свой транспорт достаточно передать в `HttpClient`, `AsyncHttpClient` или `UrllibFallbackClient`:

```python
from chutils.http import HttpClient, HttpTransport, HttpResponse


class CustomTransport:
    def request(self, method, url, *, headers, json_data=None, data=None, timeout=None) -> HttpResponse:
        return HttpResponse(200, {}, b"ok", 0.01, url)

    def close(self) -> None:
        pass


with HttpClient(base_url="https://api.example.com", transport=CustomTransport()) as client:
    response = client.get("/status")
```

---

## Отказоустойчивость (`ResiliencePolicy`)

`ResiliencePolicy` объединяет retry с экспоненциальным backoff, timeout, ограничение конкурентности
и Circuit Breaker. Состояние Circuit Breaker вынесено в `CircuitBreakerState`
(`chutils.http.circuit_breaker`), а исполнитель синхронных/асинхронных вызовов с timeout и семафорами —
в `ResilienceRuntime` (`chutils.http.resilience_runtime`). Общий цикл повторных попыток и обработка исключений вынесены во внутреннее состояние `_RetryState`, используемое `apply_sync` и `apply_async`. Публичный API политики при этом не изменился.

`ResiliencePolicy` фиксирует отказ Circuit Breaker только на итоговой неудаче запроса (а не на каждой попытке) и не
повторяет операцию после `ChutilsTimeoutError` или пользовательского `TimeoutError`. `ResilienceRuntime` резервирует
бюджет синхронных вызовов до отправки задачи и освобождает его при завершении или отмене `Future`. Лимит равен
`max(1, max_concurrency) * 2` при заданном `max_concurrency` и `16` иначе. Если бюджет занят ещё выполняющимися
исправными задачами, новый вызов ждёт освобождения слота не дольше оставшегося deadline (после ожидания deadline
проверяется повторно) и при его истечении получает `ChutilsTimeoutError`. Если все слоты заняты зависшими после таймаута
задачами, вызов сразу получает `ChutilsTimeoutError` (например, при `max_concurrency=1` две незавершённые задачи
заполняют бюджет). `ResilienceRuntime` отличает `TimeoutError` из вызываемой функции от срабатывания собственного
timeout и после таймаута заменяет пул синхронных потоков, удаляя отброшенный пул из внутреннего реестра, чтобы зависший
вызов не блокировал новые. Отменённая до запуска задача по истечении срока также приводит к `ChutilsTimeoutError`. Таймаут не прерывает уже запущенную функцию: worker-поток может продолжить работу и вызвать
побочные эффекты после возврата. Пул можно освободить явным вызовом `ResilienceRuntime.close()`; после закрытия следующий синхронный вызов снова создаёт пул.

```python
from chutils.http import ResiliencePolicy

policy = ResiliencePolicy(retries=3, timeout=5.0, max_concurrency=10)
```

