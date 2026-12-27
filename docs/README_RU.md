# chutils: Рутина — в прошлом!

[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](https://opensource.org/licenses/MIT)
[![Python](https://img.shields.io/badge/python-3.11%2B-blue.svg)](https://www.python.org/downloads/)
[![PyPI version](https://badge.fury.io/py/chutils.svg)](https://badge.fury.io/py/chutils)
[![Documentation](https://img.shields.io/badge/документация-читать-brightgreen)](https://Chu4hel.github.io/chutils/)

**chutils** — это набор простых утилит для Python, который избавляет от повторяющейся настройки конфигурации,
логирования и секретов в ваших проектах.

Начните новый проект и сразу сфокусируйтесь на главном, а не на рутине.

Полная документация доступна на [нашем сайте](https://Chu4hel.github.io/chutils/).

## Проблема

Каждый раз, начиная новый проект, приходится решать одни и те же задачи:

- Как удобно читать настройки из файла конфигурации?
- Как настроить логирование, чтобы сообщения писались и в консоль, и в файл с ежедневной ротацией?
- Как безопасно хранить API-ключи, не прописывая их в коде?
- Как сделать, чтобы всё это работало "из коробки", без прописывания путей?

**chutils** предлагает готовые решения для всех этих проблем.

## Ключевые возможности

- **✨ Ноль конфигурации:** Библиотека **автоматически** находит корень вашего проекта и файлы `config.yml`,
  `config.yaml`, `config.json` или `config.ini`. Используется **ленивая инициализация** — никаких тяжелых действий до
  реального обращения к функциям.
- **⚙️ Гибкая конфигурация:** Поддержка `YAML`, `JSON` и `INI` форматов. Простые функции для получения типизированных
  данных.
- **✍️ Продвинутый логгер:** Функция `setup_logger()` "из коробки" настраивает логирование в консоль и в ротируемые
  файлы. Возвращает кастомный логгер с дополнительными уровнями отладки (`devdebug`, `mediumdebug`) и **автоматическим
  маскированием секретов**, а также **умным определением ширины консоли** для IDE.
- **🔒 Безопасное хранилище секретов:** Модуль `secret_manager` предоставляет простой интерфейс для сохранения и
  получения секретов через системный `keyring` с автоматическим откатом к `.env` файлам.
- **🚀 CLI Booster:** Превращайте любую функцию в CLI-инструмент за секунды с помощью декоратора `@cli_command` с
  автоматическим маппингом типов и парсингом докстрингов.
- **⏰ Painless Datetime:** Всегда "осведомленные" UTC утилиты времени, умный парсинг и человекочитаемые интервалы.
- **📡 Распределенное трассирование:** Бесшовная интеграция с OpenTelemetry, декоратор `@trace` и автоматическая связь
  логов с трассами.
- **🔍 Config Diagnostics:** Интерактивная трассировка источников и приоритетов настроек через команду `config debug`.
- **🌐 Дистанционная конфигурация:** Загрузка настроек через HTTP/HTTPS с поддержкой фонового обновления и
  fallback-режима.
- **🔄 Hot-Reload конфигурации:** Поддержка автоматического обновления настроек при изменении файлов `config.yml` или
  `config.local.yml` без перезапуска приложения (требуется `pip install chutils[watch]`).
- **🛡️ Безопасные пути:** Предотвращение атак Path Traversal путем безопасного разрешения файловых путей относительно
  базовой директории с помощью `resolve_safe_path()`.
- **🤖 Линтер AI-готовности:** Проверка кодовой базы на готовность к работе с ИИ (строгая типизация, стандартизированные
  docstrings, синхронизация API map, контроль зависимостей файлов) через команду `chutils dev ai-lint`.
- **✅ Валидация данных (chutils.validation):** Универсальный модуль валидации структурированных данных и JSON на базе
  Pydantic с возможностью декорации функций `@validate_call` и выводом детальных красивых таблиц ошибок.
- **🩺 Diagnostics API (chutils.diagnostics):** Асинхронный и потокобезопасный мониторинг жизнедеятельности системы с
  контролем таймаутов, встроенными проверками (keyring, config) и хелперами для веб-фреймворков (FastAPI, Flask).
- **🎭 Браузерный антидетект и биомеханика:** Продвинутая маскировка браузеров, биомеханика мыши (WindMouse), профили и умные прокси вынесены в отдельную специализированную библиотеку [browser-stealth](https://github.com/Chu4hel/browser-stealth) начиная с v4.0.0.
- **🧩 Решение капч:** Клиенты и алгоритмы решения капчи (RuCaptcha, Anti-Captcha, CapMonster, GeeTest, reCAPTCHA Enterprise) вынесены в отдельную специализированную библиотеку [pycaptcha-hub](https://github.com/Chu4hel/pycaptcha-hub).
- **⚡ Поддержка Async:** Большинство функций имеют асинхронные версии (с префиксом `a`) для работы в неблокирующем
  режиме.
- **🚀 Готовность к работе:** Просто установите и используйте.

## Установка

```bash
poetry add chutils
```

Или с помощью pip:

```bash
pip install chutils
```

Для работы с системным хранилищем ключей (keyring) и командами `chutils secrets` установите опциональный extra:

```bash
pip install "chutils[secrets]"
```

## Примеры использования

В папке [examples](https://github.com/Chu4hel/chutils/tree/main/examples) вы найдете готовые к запуску скрипты,
демонстрирующие ключевые возможности
библиотеки. Каждый пример сфокусирован на одной конкретной задаче.

## Быстрый старт

### 1. Работа с конфигурацией

1. (Опционально) Создайте файл `config.yml` в корне вашего проекта:

   ```yaml
   # config.yml
   Database:
     host: localhost
     port: 5432
   ```

2. Получайте значения в коде:

   ```python
   from chutils import get_config_value, get_config_int

   db_host = get_config_value("Database", "host", fallback="127.0.0.1")
   db_port = get_config_int("Database", "port", fallback=5432)
   ```

#### Валидация через Pydantic (Опционально)

Если вам нужна строгая типизация и валидация, вы можете использовать Pydantic модели (требуется
`pip install chutils[pydantic]`):

```python
from pydantic import BaseModel
from chutils import get_config


class AppConfig(BaseModel):
    app_name: str
    version: str


# Функция вернет экземпляр модели AppConfig
cfg = get_config(model=AppConfig)
print(cfg.app_name)
```

Вы также можете валидировать отдельные секции:

```python
from chutils import get_config_section

db_cfg = get_config_section("Database", model=MyDbModel)
```

#### Переопределение через переменные окружения

Вы можете переопределить любое значение из конфигурационного файла с помощью переменных окружения. Это особенно полезно
при работе с Docker или Kubernetes.

- **Шаблон:** `CH_[SECTION]__[KEY]` (рекомендуется) или `CH_[SECTION]_[KEY]` (в верхнем регистре). Двойное подчёркивание `__` является явным разделителем уровней вложенности (стандарт 12-Factor / Pydantic).
- **Пример:** Переменная `CH_DATABASE__PORT=6000` или `CH_DATABASE_PORT=6000` перекроет значение `port` в секции `Database`.

Если вам нужно полностью отключить этот механизм (например, в целях безопасности), установите переменную окружения
`CH_DISABLE_ENV_OVERRIDE=true`.

#### Переопределение локальным файлом (`config.local.yml`)

Вы можете создать `config.local.yml` рядом с основным файлом. Значения из него будут **переопределять** основные (но
уступать переменным окружения `CH_*`). Это
удобно для локальной разработки или хранения секретов (не забудьте добавить `*.local.*` в `.gitignore`).

### 2. Hot-Reload конфигурации

Вы можете настроить приложение так, чтобы оно реагировало на изменения в файлах конфигурации в реальном времени.

```python
from chutils import start_config_watcher, on_config_change, get_config_value


def reload_logic():
    print("Конфигурация обновилась!")
    # Здесь можно обновить состояние приложения
    db_url = get_config_value("Database", "url")


# Регистрируем коллбэк
on_config_change(reload_logic)

# Запускаем мониторинг (требуется пакет watchdog)
start_config_watcher()
```

Для работы этой функции необходимо установить пакет `watchdog`:
`pip install chutils[watch]`

### 3. Настройка логирования

```python
from chutils import setup_logger_from_config, ChutilsLogger

# Автоматически читает настройки из секции [Logging] в config.yml
logger: ChutilsLogger = setup_logger_from_config()

logger.info("Приложение запущено.")
logger.devdebug("Очень подробное сообщение (уровень 9).")
```

#### Структурированное логирование (JSON)

Если вам нужно выводить логи в формате JSON для ELK или Splunk (требуется `pip install chutils[json]`):

```python
# Через код
logger = setup_logger(json_format=True)

# Или через конфиг в секции [Logging]
# json_format: true
```

#### Контекстное логирование (ContextVar)

Вы можете привязывать метаданные к текущему контексту выполнения (потоку или корутине), и они будут автоматически
добавляться во все сообщения логов.

```python
from chutils import setup_logger, bind_context, unbind_context

logger = setup_logger()

# Привязываем ID запроса и имя пользователя к текущему контексту
token = bind_context(request_id="REQ-123", user="admin")
try:
    logger.info("Действие выполнено")
    # Текст: ... [request_id=REQ-123 user=admin] Действие выполнено
    # JSON: {..., "message": "Действие выполнено", "context": {"request_id": "REQ-123", "user": "admin"}}
finally:
    unbind_context(token)
```

#### Управление через переменные окружения

- `CH_LOG_JSON=true`: Принудительно включает JSON-формат.
- `CH_LOG_NO_TIME=true`: Удаляет дату/время из формата (удобно для чистых логов в Docker).
- `CH_LOG_NO_FILE=true`: Полностью отключает создание файлов логов.

Переменные имеют **высший приоритет** над кодом и конфигурационным файлом.

### 4. Управление секретами

`SecretManager` предоставляет абстракцию для работы с секретами с поддержкой цепочки провайдеров (`SecretProvider`) и
автоматическим механизмом fallback.

По умолчанию, если `keyring` доступен (`pip install chutils[secrets]`), `SecretManager` опрашивает провайдеров в порядке: **Keyring > .env файл > Переменные окружения**. Если `keyring` не установлен, провайдер keyring пропускается, и цепочка переходит к **.env файл > Переменные окружения**.

```python
from chutils import SecretManager

secrets = SecretManager("my_awesome_app")

# Сохранить (будет записано в первый доступный для записи провайдер)
secrets.save_secret("API_KEY", "secret-value-123")

# Получить значение
key = secrets.get_secret("API_KEY")
```

#### Встроенные провайдеры секретов

Вы можете явно настроить список используемых провайдеров:

```python
from chutils import SecretManager
from chutils.secret_manager.providers import (
    KeyringProvider,
    DotEnvProvider,
    EnvProvider,
)

secrets = SecretManager(
    service_name="my_app",
    providers=[KeyringProvider(), DotEnvProvider(), EnvProvider()],
)
```

#### Облачные провайдеры (Cloud Secret Managers)

Библиотека поддерживает интеграцию с AWS Secrets Manager и Google Secret Manager:

```python
from chutils import SecretManager
from chutils.secret_manager.providers import (
    AWSSecretManagerProvider,
    GCPSecretManagerProvider,
    EnvProvider,
)

# Инициализируем облачные провайдеры (требуется установка chutils[aws,gcp])
aws_provider = AWSSecretManagerProvider(region_name="us-east-1")
gcp_provider = GCPSecretManagerProvider(project_id="my-gcp-project")

# Создаем менеджер секретов с цепочкой: AWS -> GCP -> Переменные окружения.
# Если обращение к AWS/GCP вызовет ошибку сети или секрет там отсутствует,
# SecretManager залогирует предупреждение и автоматически перейдет к EnvProvider (Fallback).
secrets = SecretManager(
    service_name="my_service", providers=[aws_provider, gcp_provider, EnvProvider()]
)
```

Для установки необходимых облачных зависимостей используйте:

```bash
pip install chutils[aws]   # Для AWS (boto3)
pip install chutils[gcp]   # Для GCP (google-cloud-secret-manager)
pip install chutils[full]  # Для основных опциональных зависимостей
```

#### Отключение Keyring (Опционально)

В Docker или CI/CD, где `keyring` недоступен, можно подавить варнинги:

- Установите переменную `CH_DISABLE_KEYRING_WARNING=true`.
- Или добавьте `disable_keyring: true` в секцию `secrets` в `config.yml`.

### 5. Безопасное разрешение путей

Безопасно разрешайте относительные и абсолютные пути относительно базовой директории, чтобы предотвратить уязвимости
обхода директорий (Path Traversal):

```python
from chutils.fs import resolve_safe_path
from chutils.exceptions import PathTraversalError

try:
    # Разрешает путь относительно базовой директории и проверяет его безопасность
    safe_path = resolve_safe_path("user_file.txt", base_dir="./sandbox")
    print(f"Безопасный абсолютный путь: {safe_path}")
except PathTraversalError as e:
    print(f"Обнаружен обход пути! Запрошен: {e.context.get('attempted_path')}")
```

## Обзор API

### Конфигурация (`chutils.config`)

- `get_config_value(section, key, fallback=None, config=None, required=False)` / `aget_config_value(...)`
- `aget_config(model=None)`: асинхронно загружает всю конфигурацию (при необходимости с валидацией Pydantic-моделью).
- `get_config_int`, `get_config_boolean`, `get_config_list`, `get_config_path` (все поддерживают параметры `fallback` и
  `required`; `config` — необязательный заранее загруженный словарь)
- `save_config_value(section, key, value, notify=True)` / `asave_config_value()`
- Параметр `notify=False` позволяет обновить файл без срабатывания Hot-Reload коллбэков.

### Логирование (`chutils.logger`)

- `setup_logger(name="app_logger", config_section_name=None, log_level=None, log_file_name=None, file_logging=None,
  force_reconfigure=False, rotation_type=None, max_bytes=None, compress=None, ...)`
- Уровни: `logger.devdebug` (9), `logger.mediumdebug` (15) и стандартные.

### Секреты (`chutils.secret_manager`)

- `SecretManager(service_name=None, prefix=None, auto_mask_logs=True, providers=None)`
- `save_secret` / `asave_secret`
- `get_secret(key, fallback=None, required=False)` / `aget_secret(...)`
- `delete_secret` / `adelete_secret`

### Манифест окружения (`chutils.env`)

- `BaseEnvManifest`: Декларативное описание ожидаемых переменных окружения с типизацией Pydantic, маскированием секретов
  и методом `load()`.

### Валидация данных (`chutils.validation`)

- `validate_data(model, data)`: Валидация словарей и JSON-строк по Pydantic-модели с выбросом `ChutilsValidationError`.
- `@validate_call`: Автоматическая валидация аргументов функций с помощью Pydantic.

### Мониторинг и диагностика (`chutils.diagnostics`)

- `DiagnosticsManager`: Управление и параллельный запуск диагностических проверок с таймаутами.
- Хелперы для веб-фреймворков: `get_fastapi_health_handler` и `get_flask_health_handler`.

### Декораторы (`chutils.decorators`)

- `@log_function_details`: Логирует аргументы, время и результат функции (уровень `DEVDEBUG`).
- `@timeout(seconds, fallback)`: Ограничивает время выполнения функции. Поддерживает sync/async и опциональный
  fallback.
- `@retry`: Автоматически повторяет выполнение функции при ошибках. Поддерживает синхронные и асинхронные функции,
  экспоненциальную задержку (backoff), случайный шум (jitter) и фильтрацию исключений.

### CLI Booster (`chutils.cli_booster`)

- `@cli_command`: Превращает любую функцию в самостоятельный CLI-скрипт с автоматическим разбором аргументов.

### Файловая система (`chutils.fs`)

- `resolve_safe_path(path, base_dir)`: Безопасно разрешает путь и проверяет на попытки Path Traversal.
- `ensure_dir(path)`: Гарантирует существование директории.

#### Пример использования @retry:

```python
from chutils.decorators import retry


@retry(retries=3, delay=1.0, backoff=2.0)
def fetch_data():
    # Будет повторено до 3 раз при возникновении любого Exception
    ...
```

## Интерфейс командной строки (CLI)

Библиотека включает в себя набор утилит `chutils` для ускорения разработки и отладки.

### 1. Инициализация проекта

Быстрое создание базовой конфигурации и правил `.gitignore`:

```bash
# Интерактивный режим
chutils init

# Быстрый режим (используются значения по умолчанию)
chutils init -y
```

### 2. Валидация конфигурации

Проверьте, соответствуют ли ваши файлы конфигурации Pydantic-моделям:

```bash
# Автоматический поиск класса 'Settings' в context.py или config.py
chutils validate

# Указание конкретного пути к модели
chutils validate --model src.settings:AppConfig
```

### 3. Отладка путей поиска

Узнайте, где именно библиотека ищет файлы настроек и какой у них приоритет:

```bash
# Обычный текстовый вывод
chutils show-paths

# Машиночитаемый JSON
chutils show-paths --json
```

### 4. Управление секретами

Требуется опциональный extra keyring: `pip install "chutils[secrets]"`.

Управляйте секретами в системном хранилище (keyring) напрямую из терминала:

```bash
# Сохранить секрет
chutils secrets set API_KEY "your-secret-value" --service my_app

# Удалить секрет
chutils secrets delete API_KEY --service my_app
```

### 5. Отладка конфигурации

Узнайте точно, из какого источника пришло каждое значение:

```bash
chutils config debug
```

### 6. Линтер AI-готовности

Запуск статического аудита кодовой базы для проверки оптимизации под ИИ-разработчиков и агентов:

```bash
# Запуск линтера для текущего проекта
chutils dev ai-lint

# Запуск в строгом режиме с игнорированием путей
chutils dev ai-lint --strict --ignore "temp/,build/"
```

Подробности см. в руководстве [docs/ai_lint.md](ai_lint.md).

### 7. Синхронизация переменных окружения

Поддерживайте файлы `.env` и `.env.example` в синхронизированном состоянии с сохранением комментариев, форматирования и
маскированием значений:

```bash
# Сравнить ключи .env и .env.example без внесения изменений
chutils dev sync-env --dry-run

# Выполнить автоматическую синхронизацию
chutils dev sync-env --yes

# Указать кастомные пути к файлам
chutils dev sync-env --env-path .env.dev --example-path .env.dev.example
```

## Лицензия

Проект распространяется под лицензией MIT.
