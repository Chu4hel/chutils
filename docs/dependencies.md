# Опциональные зависимости

Библиотека `chutils` спроектирована по принципу **минимального ядра**: базовая установка (`pip install chutils`)
включает только самые необходимые пакеты и поддерживает версии **Python 3.11 – 3.15**. Расширенная функциональность активируется через
**опциональные группы зависимостей** (extras).

Документ синхронизирован с версией пакета **4.2.1**.

---

## Быстрая установка

```bash
# Минимальная установка (ядро)
pip install chutils

# Одна дополнительная группа
pip install "chutils[rich]"

# Несколько групп сразу
pip install "chutils[rich,secrets,crypto]"

# Всё включено
pip install "chutils[full]"
```

---

## Карта зависимостей по модулям

В таблице ниже указано, какая группа (extra) требуется для каждого модуля или функции.
Если группа не установлена, будет выброшено исключение `OptionalDependencyError` или
функциональность будет автоматически деградирована (отмечено иконкой ⚡).

| Extra        | Пакет                                                                                  | Модули и функции                                                                                                                                                                                                                                                                                                                                             | Поведение при отсутствии                                                                                                              |
|--------------|----------------------------------------------------------------------------------------|--------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------|---------------------------------------------------------------------------------------------------------------------------------------|
| `secrets`    | `keyring >=25.7`                                                                       | `chutils.secret_manager` — провайдер `KeyringProvider`                                                                                                                                                                                                                                                                                                       | ⚡ `SecretManager` автоматически отключает `KeyringProvider` и работает только через Env / DotEnv. Однократное предупреждение в логах. |
| `aws`        | `boto3 >=1.34`                                                                         | `chutils.secret_manager` — провайдер `AWSSecretManagerProvider`                                                                                                                                                                                                                                                                                              | `OptionalDependencyError` при попытке использовать `AWSSecretManagerProvider` без `boto3`                                             |
| `gcp`        | `google-cloud-secret-manager >=2.20`                                                   | `chutils.secret_manager` — провайдер `GCPSecretManagerProvider`                                                                                                                                                                                                                                                                                              | `OptionalDependencyError` при попытке использовать `GCPSecretManagerProvider` без SDK                                                 |
| `pydantic`   | `pydantic >=2.13`                                                                      | `chutils.config.get_config()` (параметр `model`), `chutils.config.get_config_section()` (параметр `model`), `chutils.config.export_schema()`, `chutils.config.import_model_class()`, `chutils.config.generate_yaml_template()`, `chutils.config.generate_env_template()`, `chutils.config.generate_json_schema()`, CLI: `chutils validate`, `chutils template` | `OptionalDependencyError` при вызове                                                                                                  |
| `watch`      | `watchdog >=6.0`                                                                       | `chutils.config.start_config_watcher()`                                                                                                                                                                                                                                                                                                                      | `OptionalDependencyError` при вызове                                                                                                  |
| `rich`       | `rich >=15.0`                                                                          | `chutils.logger` — Rich-форматирование логов, `chutils.cli` — красивый вывод CLI, `chutils.cli_utils.get_console()`                                                                                                                                                                                                                                          | ⚡ Автоматический fallback на стандартный `logging.StreamHandler` и простой текстовый вывод                                            |
| `json`       | `python-json-logger >=3.2`                                                             | `chutils.logger` — JSON-формат логов (`ChutilsJsonFormatter`)                                                                                                                                                                                                                                                                                                | ⚡ JSON-форматирование недоступно; используется стандартный текстовый формат                                                           |
| `date`       | `python-dateutil >=2.9`                                                                | `chutils.time.parse_datetime()`                                                                                                                                                                                                                                                                                                                              | ⚡ Парсинг дат ограничен стандартным `datetime.fromisoformat()`                                                                        |
| `metrics`    | `prometheus-client >=0.20`                                                             | `chutils.metrics.prometheus` — класс `PrometheusMetricsProvider`                                                                                                                                                                                                                                                                                             | `OptionalDependencyError` при инициализации                                                                                           |
| `text`       | `rapidfuzz >=3.9`                                                                      | `chutils.text.is_significant_difference()`                                                                                                                                                                                                                                                                                                                   | `OptionalDependencyError` при вызове                                                                                                  |
| `crypto`     | `cryptography >=42.0`                                                                  | `chutils.crypto` — `encrypt_portable()`, `decrypt_portable()`, `encrypt_file()`, `decrypt_file()`                                                                                                                                                                                                                                                            | `OptionalDependencyError` при вызове                                                                                                  |
| `web`        | `httpx >=0.27`                                                                         | `chutils.http` — `HttpClient`, `AsyncHttpClient`, `ProxyPool`, `UserAgentRotator`; HTTP-клиент с ротацией прокси и User-Agent                                                                                                                                                                                                                             | ⚡ `HttpClient` без `httpx` деградирует на `UrllibFallbackClient`; `AsyncHttpClient` требует `httpx` (`OptionalDependencyError`); `ProxyPool` и `UserAgentRotator` не требуют `httpx`                  |
| `websockets` | `websockets >=14.0`                                                                    | `chutils.http.streaming` — `AsyncWebSocketClient`, `WebSocketClient`; клиенты для работы с WebSockets                                                                                                                                                                                                                                                        | `OptionalDependencyError` при вызове                                                                                                  |
| `tls`        | `curl-cffi >=0.7`                                                                      | `chutils.http` — `TLSSession`, `TLSAsyncClient`; клиенты с TLS/JA3/HTTP2 impersonation для обхода Cloudflare/WAF                                                                                                                                                                                                                                             | По умолчанию (`fallback_to_standard=False`) — `OptionalDependencyError`; при `fallback_to_standard=True` — ⚡ fallback на стандартный клиент: синхронно на `HttpClient` (`httpx` или `urllib`), асинхронно на `AsyncHttpClient` (требует `httpx` или собственный асинхронный транспорт) |
| `db`         | `sqlalchemy[asyncio] >=2.0`, `asyncpg >=0.29`, `aiosqlite >=0.20`, `alembic >=1.13`    | `chutils.db` — `DatabaseManager` (SQLAlchemy async); CLI: `chutils db` (Alembic)                                                                                                                                                                                                                                                                             | `OptionalDependencyError` при импорте `chutils.db` без SQLAlchemy и при вызове команд `chutils db` без Alembic                       |
| `redis`      | `redis >=5.0`                                                                          | `chutils` / `chutils.store.backends.redis` — бэкенд `RedisStore` (не экспортируется из `chutils.store`)                                                                                                                                                                                                                                                                                                                       | Импорт и создание `RedisStore` проходят без `redis`; `OptionalDependencyError` — при первой операции с хранилищем                                                             |
| `vk`         | `pydantic >=2.13.4,<3.0.0`                                                             | `chutils.vk` — `VKCallbackRouter`, `VKCallbackError`; в группу включён `pydantic`                                                                                                                                                                                                                                                                            | — (модуль `chutils.vk` не импортирует `pydantic` напрямую)                                                                            |
| `vkma`       | `pydantic >=2.13.4,<3.0.0`                                                             | `chutils.vkma` — валидация `launchParams` / `initData` VK Mini Apps, Pydantic-модель `VKMALaunchParams`                                                                                                                                                                                                                                                      | `ImportError` при импорте `chutils.vkma` без `pydantic`                                                                               |
| `reloader`   | `pydantic >=2.13.4,<3.0.0`                                                             | `chutils.reloader` — горячая перезагрузка и graceful restart, Pydantic-модели `ReloadReport`, `ReloadStrategy`                                                                                                                                                                                                                                              | `ImportError` при импорте `chutils.reloader` без `pydantic`                                                                           |
| `issues`     | `pydantic >=2.13.4,<3.0.0`                                                             | `chutils.issues` — локальный issue tracker и crash reporter, Pydantic-модели `Issue`, `IssueUpdateProposal`                                                                                                                                                                                                                                                 | `ImportError` при импорте `chutils.issues` без `pydantic`                                                                             |
| `qt`         | `PyQt6 >=6.6`                                                                          | `chutils.qt` — `QtLogHandler`, `run_async_task`, `BaseMainWindow`, `BaseDialog`                                                                                                                                                                                                                                                                              | `OptionalDependencyError` при вызове                                                                                                  |
| `qt-pyside`  | `PySide6 >=6.6`                                                                        | `chutils.qt` — `QtLogHandler`, `run_async_task`, `BaseMainWindow`, `BaseDialog` (PySide6 бэкенд)                                                                                                                                                                                                                                                             | `OptionalDependencyError` при вызове                                                                                                  |
| `otel`       | `opentelemetry-api`, `opentelemetry-sdk`, `opentelemetry-exporter-otlp` (все `>=1.41`) | `chutils.tracing` — `setup_tracing()`, `@trace`, `get_tracer()`                                                                                                                                                                                                                                                                                             | ⚡ Декоратор `@trace` становится no-op (просто возвращает оригинальную функцию). `get_tracer()` возвращает `None`.                    |
| `testing`    | `pytest >=9.0`                                                                         | `chutils.testing` — фикстуры для тестов (`mock_chutils_config`, `mock_chutils_secrets`, `capture_chutils_logs`)                                                                                                                                                                                                                                              | `ImportError` при попытке импорта                                                                                                     |
| `full`       | Почти все пакеты (кроме `db`, `redis`, `tls` и взаимоисключающих `qt` / `qt-pyside`)    | Базовая и расширенная функциональность библиотеки (без отдельных extras `vk`, `vkma`, `reloader`, `issues` как групп; их общая зависимость `pydantic` входит в `full`)                                                                                                                                                                                        | —                                                                                                                                     |

> [!IMPORTANT]
> **Вынос браузерной автоматизации и капча-решателей:**  
> Начиная с версии 4.0.0:
> - Функционал биомеханики (WindMouse), маскировки браузеров (Playwright, nodriver, Selenium, WebDriver BiDi), менеджера профилей и умного резолвера прокси вынесен в отдельную библиотеку [browser-stealth](https://github.com/Chu4hel/browser-stealth).
> - Клиенты для решения капч (RuCaptcha, Anti-Captcha, CapMonster, GeeTest, reCAPTCHA Enterprise) вынесены в отдельную библиотеку [pycaptcha-hub](https://github.com/Chu4hel/pycaptcha-hub).

> [!NOTE]
> Группа `chutils[full]` намеренно **не включает** GUI биндинги (`PyQt6` / `PySide6`), `db`, `redis` и `tls`,
> а также отдельные extras `vk`, `vkma`, `reloader` и `issues` как группы (их общая зависимость `pydantic` в `full` уже входит).
> Пользователь выбирает конкретную графическую библиотеку или инфра-хранилище под свой стек. Для добавления Qt
> установите `chutils[full,qt]` или `chutils[full,qt-pyside]`.

---

## Типы поведения при отсутствии зависимости

### ⚡ Изящная деградация (Graceful Degradation)

Модули, отмеченные значком ⚡, **не выбрасывают ошибку** при отсутствии зависимости.
Вместо этого они автоматически переключаются на более простой, встроенный вариант работы:

```python
# rich не установлен — вывод будет простым текстом, без ошибок
from chutils.cli_utils import get_console

console = get_console()  # вернёт fallback-обёртку
```

### `OptionalDependencyError`

Модули без пометки ⚡ выбрасывают специализированное исключение при попытке использования
недоступной функциональности:

```python
from chutils.exceptions import OptionalDependencyError

try:
    from chutils.crypto import encrypt_portable

    result = encrypt_portable("секретные данные", "seed")
except OptionalDependencyError as e:
    print(f"Ошибка: {e.message}")
    print(f"Совет: {e.hint}")
    # Ошибка: Required package 'cryptography' is not installed.
    # Совет: pip install chutils[crypto]
```

---

## Рекомендации по выбору

| Сценарий                                   | Рекомендуемая установка           |
|--------------------------------------------|-----------------------------------|
| Микросервис с YAML-конфигом                | `pip install chutils`             |
| Проект с красивым CLI-выводом              | `pip install "chutils[rich]"`     |
| Проект с секретами в системном хранилище   | `pip install "chutils[secrets]"`  |
| Проект с Pydantic-моделями конфигурации    | `pip install "chutils[pydantic]"` |
| Автоматический hot-reload конфигурации     | `pip install "chutils[watch]"`    |
| Шифрование конфиденциальных данных         | `pip install "chutils[crypto]"`   |
| Мониторинг метрик через Prometheus         | `pip install "chutils[metrics]"`  |
| Нечёткое сравнение текстов                 | `pip install "chutils[text]"`     |
| Распределённая трассировка (OpenTelemetry) | `pip install "chutils[otel]"`     |
| Умный HTTP-клиент с ротацией proxy/UA      | `pip install "chutils[web]"`      |
| Полная установка для разработки            | `pip install "chutils[full]"`     |

---

*Последнее обновление карты зависимостей: 2026-12-25 (для версии 4.2.1).*
