# Справочник API

В этом разделе находится документация, автоматически сгенерированная из исходного кода `chutils`.
Все детали реализации, приоритеты настроек, форматы переменных окружения (включая разделитель вложенности `__`, AliasChoices и автоматический парсинг JSON-списков) и примеры перенесены непосредственно в докстринги модулей и функций.

Ленивые экспорты корневого пакета, `chutils.config` и `chutils.logger` используют общий лёгкий модуль `chutils._lazy` (`resolve_lazy_attr` и `lazy_dir`). Карты `_LAZY_MAPPING` хранятся на уровне модулей, а `__getattr__` и `__dir__` делегируют загрузку и интроспекцию общему helper.

## Пакет `chutils`

::: chutils
options:
members: [init]

## Модуль `config`

::: chutils.config
options:
members:

- get_config
- aget_config
- get_config_value
- aget_config_value
- get_config_int
- get_config_float
- get_config_boolean
- get_config_list
- get_config_section
- get_config_path
- save_config_value
- asave_config_value
- start_config_watcher
- stop_config_watcher
- on_config_change
- get_base_dir
- get_config_file_path
- is_config_loaded
- are_paths_initialized
- get_config_paths
- generate_yaml_template
- generate_env_template
- generate_json_schema
- export_schema
- import_model_class
- register_provider
- reset_providers
- BaseConfigProvider
- DictConfigProvider
- trigger_reload
- start_webhook_server
- stop_webhook_server
- SseConfigClient
- WebhookConfigServer
- verify_webhook_request
- create_fastapi_webhook_route
- create_flask_webhook_route

Ленивые экспорты `chutils.config` (`generator`, `schema`, `sse`, `webhook_server`, `integrations`) описаны в `_LAZY_MAPPING` на уровне модуля и загружаются через общий `chutils._lazy`; `dir(chutils.config)` включает как обычные, так и ленивые имена.

## Модуль `config.custom_providers` (Custom Config Providers API)

::: chutils.config.custom_providers
options:
members:

- BaseConfigProvider
- DictConfigProvider

## Модуль `config.env_overrides` (Переопределения окружения и Pydantic-алиасы)

::: chutils.config.env_overrides
options:
members:

- is_env_override_disabled
- enrich_config_data_with_pydantic_aliases
- collect_env_overrides
- apply_env_overrides

## Модуль `config.loader` (Загрузка конфигурации)

::: chutils.config.loader
options:
members:

- load_config_data

## Модуль `config.persistence` (Сохранение конфигурации)

::: chutils.config.persistence
options:
members:

- persist_config_value

## Модуль `logger`

::: chutils.logger
options:
members:

- setup_logger
- setup_logger_from_config
- get_logger
- LazyLogger
- ChutilsLogger
- DEVDEBUG_LEVEL_NUM
- MEDIUMDEBUG_LEVEL_NUM
- FlappingFilter
- add_global_handler
- remove_global_handler
- get_global_handlers
- clear_global_handlers
- InterceptHandler
- capture_standard_logging
- intercept_all
- restore_standard_logging

Ленивые экспорты `chutils.logger` используют общий `chutils._lazy`: `_LAZY_MAPPING` определяет загружаемые через `__getattr__` имена, а `__dir__` возвращает их вместе со служебными атрибутами.

## Модуль `context`

::: chutils.context
options:
members:

- bind_context
- unbind_context
- clear_context
- ContextFilter

## Модуль `lifecycle` (Управление жизненным циклом)

::: chutils.lifecycle
options:
members:

- register_cleanup
- setup_graceful_shutdown
- run_cleanup
- async_run_cleanup
- lifecycle
- async_lifecycle
- AsyncLifecycleContext

## Модуль `cli_booster` (Быстрое создание CLI)

::: chutils.cli_booster
options:
members:

- cli_command

## Модуль `time` (Работа со временем)

::: chutils.time
options:
members:

- utc_now
- parse_datetime
- humanize_timedelta

## Модуль `tracing` (Распределенное трассирование)

::: chutils.tracing
options:
members:

- trace
- setup_tracing
- IS_OTEL_AVAILABLE

## Модуль `features` (Фича-флаги)

::: chutils.features
options:
members:

- is_feature_enabled
- require_feature

## Модуль `cache` (Умное кэширование)

::: chutils.cache
options:
members:

- cache_with_ttl
- BaseCacheBackend
- InMemoryCacheBackend

`InMemoryCacheBackend` использует общее потокобезопасное TTL-хранилище `chutils._ttl.TTLStorage` и читает его напрямую под внутренними блокировками в `get_with_presence`/`aget_with_presence`; переопределение в подклассе только `get`/`aget`/`exists`/`aexists` на это чтение не влияет — для изменения логики наличия переопределите `get_with_presence`/`aget_with_presence`. Методы `exists()`/`aexists()` возвращают `True` и для сохранённого `None`. Базовая реализация `BaseCacheBackend` получает наличие и значение одним чтением `get`/`aget` с уникальным default-маркером, а при полученном `None` уточняет наличие через `exists`/`aexists`. Для duck-typed кэшей без `get_with_presence`/`aget_with_presence` декоратор `cache_with_ttl` получает значение через `get`/`aget` с уникальным default-маркером, а при отсутствии его поддержки — через `get`/`aget` и `exists`/`aexists`. Декоратор `cache_with_ttl` поддерживает настраиваемый `key_builder`, через который `store_cache` переиспользует общую машинерию кэширования, а также параметр `cache_none`: при `cache_none=True` результат `None` тоже считается попаданием в кэш и возвращается при повторном вызове с теми же аргументами. При `sliding=True` попадание с `None` не перезаписывает кэш; результат вычисления, начатого до инвалидации ключа, не записывается после неё, а маркеры поколений хранятся только для активных вычислений. Версии ключей уникальны и не переиспользуются после удаления, а компенсация поздней записи сравнивает значение с учётом сериализатора backend через round-trip (для JSON `tuple`/`list` и ключи `None`/`bool`, для backend без сериализации — точное сравнение). При общем `StoreManager` для нескольких функций `store_cache.clear()`/`aclear()` сбрасывает поколения только очищающей обёртки.

## Модуль `secret_manager`

::: chutils.secret_manager
options:
members:

- SecretManager
- SecretProvider
- KeyringProvider
- DotEnvProvider
- EnvProvider

## Модуль `config.diagnostics` (Отладка конфигурации)

::: chutils.config.diagnostics
handler: python

## Модуль `fs`

::: chutils.fs
options:
members:

- ensure_dir
- atomic_write
- get_temp_file

## Модуль `crypto` (Шифрование данных и файлов)

::: chutils.crypto
options:
members:

- encrypt_portable
- decrypt_portable
- encrypt_file
- decrypt_file

## Модуль `telegram` (Интеграция и контроль доступа Telegram-ботов)

::: chutils.telegram
options:
members:

- is_admin
- admin_only
- AdminFilter
- SecretUserFilter
- TelegramRateLimiter
- tg_rate_limit
- TelegramThrottlingMiddleware
- TelegramLoggingMiddleware
- AccessListManager
- allowed_only
- trace_telegram_update
- escape_markdown
- escape_html
- smart_truncate
- split_message
- TelegramLogHandler
- HealthCheckAlertBridge
- send_alert
- build_inline_keyboard
- PaginatorKeyboard

## Декораторы

::: chutils.decorators
options:
members:

- retry
- log_function_details
- timeout
- rate_limit
- circuit_breaker

Декоратор `timeout` отличает собственный таймаут от `TimeoutError`, возникшего внутри декорируемой функции: пользовательское исключение пробрасывается без подмены на `ChutilsTimeoutError`. Синхронная функция выполняется в отдельном потоке; по истечении лимита вызов возвращает результат или исключение таймаута, не дожидаясь завершения потока. Если задача была отменена до запуска, возвращается `fallback` или `ChutilsTimeoutError`. Уже запущенная функция не останавливается и может продолжить работу и вызвать побочные эффекты после возврата; позднее исключение этого worker-потока не подменяет результат таймаута.

## Модуль `events` (Шина событий)

::: chutils.events
options:
members:

- EventBus
- ErrorStrategy
- subscribe
- publish
- publish_async

## Модуль `tasks` (Планировщик фоновых задач)

::: chutils.tasks
options:
members:

- periodic_task
- start_scheduler
- stop_scheduler
- ErrorStrategy

## Модуль `di` (Внедрение зависимостей)

::: chutils.di
options:
members:

- Container
- provide
- inject
- Inject

## Модуль `metrics` (Абстракция для метрик)

::: chutils.metrics
options:
members:

- increment
- set_gauge
- observe
- timer
- generate_latest
- get_provider
- set_provider
- clear

## Исключения

::: chutils.exceptions

## Тестирование

Подробную информацию о pytest-фикстурах для тестирования приложений с `chutils` см. в
разделе [Тестирование с chutils](./testing.md).

::: chutils.testing

## Модуль `dev` (AI-валидация и аудит)

::: chutils.dev
options:
members:

- Rule
- LintResult
- LinterEngine
- collect_context_slice
- run_interactive_menu
- generate_few_shot_bank
- MockServerRunner
- Scaffolder
- generate_workflow_yaml

## Модуль `diagnostics` (Мониторинг работоспособности)

::: chutils.diagnostics
options:
members:

- DiagnosticsManager
- CheckResult
- HealthReport
- get_fastapi_health_handler
- get_flask_health_handler

## Модуль `env` (Манифест окружения)

::: chutils.env
options:
members:

- BaseEnvManifest
- is_rich_enabled
- is_otel_enabled

## Модуль `validation` (Валидация данных)

::: chutils.validation
options:
members:

- validate_data
- validate_call

## Модуль `plugins` (Система плагинов)

::: chutils.plugins
options:
members:

- register_plugin
- registry
- PluginRegistry
- PluginError
- BasePlugin
- SecretProviderPlugin
- ConfigProviderPlugin
- LoggerHandlerPlugin
- MetricsPlugin
- CaptchaSolverPlugin
- TaskQueuePlugin
- BrowserStealthPlugin
- HttpBackendPlugin

## Модуль `http` (HTTP-клиент и отказоустойчивость)

::: chutils.http
options:
members:

- HttpClient
- AsyncHttpClient
- HttpTransport
- AsyncHttpTransport
- HttpxSyncTransport
- HttpxAsyncTransport
- ResiliencePolicy
- HttpResponse
- CaseInsensitiveHeaders
- UrllibFallbackClient
- get
- post
- put
- delete
- patch

Синхронный `HttpClient`, `AsyncHttpClient` и `UrllibFallbackClient` используют общие хелперы `chutils.http.orchestration`: `PreparedRequest`, `prepare_request`, `log_request`, `log_response`, `execute_sync_attempt` и `execute_async_attempt` для подготовки запроса, маскированного логирования и выполнения попытки через `ResiliencePolicy`. В `ResiliencePolicy` методы `apply_sync` и `apply_async` используют общее внутреннее состояние цикла попыток `_RetryState` для retry/backoff и обработки исключений. Streaming-клиенты SSE и WebSocket используют общие базовые классы `_BaseStreamingClient`, `_BaseSSETransport` и `_BaseWebSocketTransport`, а также общий WebSocket heartbeat/reconnect-хелпер `_accept_message`.

Проверки `is_http_transport` и `is_async_http_transport` дополнительно сверяют сигнатуру метода `request` с контрактом (`headers`, `json_data`, `data`, `timeout` или `**kwargs`). Запрос с одновременно переданными `json_data` и `data` отклоняется с `ValueError`. Если `httpx` не установлен, передача низкоуровневого транспорта в `HttpClient` вызывает `OptionalDependencyError`. `ResilienceRuntime.close()` освобождает пул потоков; после закрытия следующий синхронный вызов снова создаёт пул. После срабатывания timeout синхронный пул заменяется и удаляется из внутреннего реестра, чтобы зависший вызов не блокировал новые, а Circuit Breaker фиксирует только итоговый отказ запроса. `ResilienceRuntime` резервирует бюджет синхронных вызовов до отправки задачи и освобождает его при завершении или отмене `Future`; лимит равен `max(1, max_concurrency) * 2` при заданном `max_concurrency` и `16` иначе. При занятом бюджете исправных задач вызов ждёт слот до оставшегося deadline (с повторной проверкой deadline после ожидания), а при занятости зависшими задачами сразу получает `ChutilsTimeoutError`. `ResiliencePolicy` не повторяет операцию после `TimeoutError`. `prepare_request` объединяет `default_headers` только для того же нормализованного origin, совпадающего с `base_url`, до проверки в транспорте; origin определяется по правилам httpx с учётом `base_url` подставленного httpx-клиента и адреса фактической отправки, а заголовки объединяются регистронезависимо. Если `base_url` не задаёт origin и непустые `default_headers` отбрасываются, выдаётся `UserWarning`. Redirect строится нативным механизмом httpx (с учётом `max_redirects`, обновления `Host`, cookie jar и удаления `Authorization` клиента на чужом origin); `client.params` и `client.headers` не применяются повторно, следование разрешается только при `follow_redirects=True` у подставленного клиента, `client.auth` отключается на чужом origin и не восстанавливается при возврате на исходный origin. Чувствительные заголовки клиента фильтруются относительно фактического origin первого запроса (`raw.request.url`), а `default_headers` — относительно `base_url` транспорта. Для 302/303 любой метод кроме `HEAD`, для 301 только `POST` преобразуются в `GET` с удалением заголовков тела, при 307/308 метод и тело сохраняются. Дополнительно заголовки `default_headers` (с происхождением из `HttpClient`/`AsyncHttpClient`) удаляются на стороннем origin; собственные `headers` httpx-клиента chutils не фильтрует, кроме стандартной защиты redirect. `UrllibTransport` сохраняет заголовки на same-origin redirect, очищает их при смене origin и наследует политику глобального opener приложения (`urllib.request.install_opener`), оборачивая его обработчики безопасной очисткой redirect; хелперы redirect вынесены в `chutils.http.redirects`.

## Модуль `dev` (Инструменты разработчика и Live Dev)

::: chutils.dev
options:
members:

- BaseWatcher
- PollingWatcher
- WatchdogWatcher
- get_watcher
- BaseRunner
- SubprocessRunner
- InProcessReloader
- LinterEngine
- MockServerRunner


## Модуль `qt` (Интеграция PyQt6 / PySide6)

::: chutils.qt
options:
members:

- QT_BINDING
- require_qt
- QtLogHandler
- setup_qt_logging
- remove_qt_logging
- QtAsyncWorker
- run_async_task
- async_to_qt
- BaseMainWindow
- BaseDialog
- TypedSignal
- BoundTypedSignal
- qt_slot
- bind_qt_signals
- AutoBindMixin

## Модуль `telegram` (Интеграция с Telegram)

::: chutils.telegram
options:
members:

- download_user_file
- send_telegram_file
- is_admin
- admin_only
- AdminFilter
- TelegramRateLimiter
- tg_rate_limit
- TelegramThrottlingMiddleware
- AccessListManager
- allowed_only
- SecretUserFilter
- trace_telegram_update
- TelegramLoggingMiddleware
- escape_markdown
- escape_html
- smart_truncate
- split_message
- TelegramLogHandler
- send_alert
- HealthCheckAlertBridge
- build_inline_keyboard
- PaginatorKeyboard

## Модуль `vk` (ВКонтакте Callback API)

::: chutils.vk
options:
members:

- VKCallbackRouter
- VKCallbackError

## Модуль `vkma` (VK Mini Apps Валидация)

::: chutils.vkma
options:
members:

- VKMALaunchParams
- VKMAValidationError
- parse_vkma_launch_params
- validate_vkma_launch_params

## Модуль `audit` (Журнал аудита)

::: chutils.audit
options:
members:

- AuditEvent
- BaseAuditBackend
- FileBackend
- SqliteBackend
- PostgresBackend
- audit_context
- audit_event

## Модуль `store` (Key-Value хранилище)

::: chutils.store
options:
members:

- StoreManager
- BaseStoreBackend
- MemoryStore
- JSONSerializer
- PickleSerializer
- RawSerializer
- PickleSecurityError

`RedisStore`, `MemcachedStore` и `store_cache` не реэкспортируются из `chutils.store`; используйте `from chutils import RedisStore, MemcachedStore, store_cache` или импорт из подмодулей.

`MemoryStore` использует общее TTL-хранилище `chutils._ttl.TTLStorage`, а `store_cache` делегирует общую логику `cache_with_ttl` через адаптер `StoreManager` → `BaseCacheBackend`. Декоратор `store_cache` включает `cache_none=True`, поэтому результат `None` также сохраняется и возвращается из кэша. При `serializer="raw"` для `MemoryStore` сохранённый `None` распознаётся `get_with_presence` как присутствующее значение; для `MemcachedStore` асинхронная запись `None` может преобразовываться в `b'None'`, и `aget_with_presence` вернёт `(True, b'None')` — выбирайте сериализатор, сохраняющий `None` (например, `json` или `pickle`). Инвалидация и `clear()`/`aclear()` учитывают поколение ключей, поэтому результат вычисления, начатого до инвалидации, не записывается после неё. При общем `StoreManager` для нескольких функций `@store_cache` `clear()`/`aclear()` сбрасывает поколения только вычислений очищающей обёртки, поэтому вычисление другой функции может записать результат после очистки. Если `clear()`/`aclear()` вернул `False`, выбросил исключение или был отменён до очистки, учёт ключей сохраняется для повторной инвалидации.

## Модуль `db` (Работа с базами данных)

::: chutils.db
options:
members:

- DatabaseManager

## Модуль `lifecycle` (Управление жизненным циклом и graceful shutdown)

::: chutils.lifecycle
options:
members:

- register_cleanup
- unregister_cleanup
- run_cleanup
- async_run_cleanup
- setup_graceful_shutdown
- lifecycle
- AsyncLifecycleContext

## Модуль `http` (HTTP-клиент и TLS Impersonation)

::: chutils.http
options:
members:

- HttpClient
- AsyncHttpClient
- HttpTransport
- AsyncHttpTransport
- HttpxSyncTransport
- HttpxAsyncTransport
- TLSSession
- TLSAsyncClient
- ProxyConfig
- ProxyHealthResult
- ProxyPoolProtocol
- create_curl_session
- create_curl_async_session
- HttpResponse
- CaseInsensitiveHeaders
- ResiliencePolicy
- UrllibFallbackClient
- AsyncEventStreamClient
- EventStreamClient
- AsyncWebSocketClient
- WebSocketClient
- ServerSentEvent
- get
- post
- put
- delete
- patch

## Модуль `http.response` (HTTP-ответы и заголовки)

::: chutils.http.response
options:
members:

- HttpResponse
- CaseInsensitiveHeaders

## Модуль `http.transport` (транспортный контракт HTTP-клиентов)

::: chutils.http.transport
options:
members:

- HttpTransport
- AsyncHttpTransport
- is_http_transport
- is_async_http_transport
- HttpxSyncTransport
- HttpxAsyncTransport

## Модуль `http.urllib_transport` (urllib-транспорт)

::: chutils.http.urllib_transport
options:
members:

- UrllibTransport

## Модуль `http.circuit_breaker` (состояние Circuit Breaker)

::: chutils.http.circuit_breaker
options:
members:

- CircuitBreakerState

## Модуль `http.resilience_runtime` (исполнитель sync/async вызовов)

::: chutils.http.resilience_runtime
options:
members:

- ResilienceRuntime

## Модуль `http.streaming` (SSE и WebSockets)

::: chutils.http.streaming
options:
members:

- ServerSentEvent
- SSEParser
- default_backoff
- AsyncEventStreamClient
- EventStreamClient
- AsyncWebSocketClient
- WebSocketClient


## Модуль `telegram`

::: chutils.telegram
options:
  members:
    - TelegramLogHandler
    - download_user_file
    - send_telegram_file
    - build_inline_keyboard
    - PaginatorKeyboard
    - HealthCheckAlertBridge

## Модуль `logger`

::: chutils.logger
options:
  members:
    - setup_logger
    - setup_logger_from_config
    - get_logger
    - LazyLogger
    - ChutilsLogger
    - SafeTimedRotatingFileHandler
    - SafeRotatingFileHandler
    - CompressingRotatingFileHandler
    - CompressingTimedRotatingFileHandler


## Модуль `reloader` (Горячая перезагрузка и Graceful Restart)

::: chutils.reloader
options:
  members:
    - HotReloadManager
    - InMemorySwapper
    - InMemorySnapshot
    - ModuleDependencyResolver
    - ProcessRestarter
    - RestartStateStore
    - ReloadTransactionTracker
    - ReloadStrategy
    - ReloadReport
    - wait_for_port_free


## Модуль `issues` (Локальный Issue Tracker и Crash Reporter)

::: chutils.issues
options:
  members:
    - FileIssueRepository
    - RuntimeErrorCapturer
    - IssueLifecycleService
    - IssueChatService
    - IIssueRepository
    - IIssueCollector
    - Issue
    - IssueUpdateProposal
    - IssueType
    - IssueSeverity
    - IssueStatus
    - IssueSource

## Примечания по унификации

- `chutils.dev.watcher` и `chutils.dev.runners` используют общий ленивый логгер `get_logger(__name__)`.
- `PrometheusMetricsProvider` создаёт метрики через реестр типов `_PROMETHEUS_METRIC_TYPES` вместо цепочки `if/elif`.








