# Руководство по миграции (v2 → v3 и v3 → v4)

Это руководство содержит описание ключевых ломающих изменений (breaking changes) при переходе с версии `2.x` на `3.0.0`,
а также с версии `3.x` на `4.0.0` библиотеки `chutils`, и инструкции по обновлению вашего кода.

---

## 1. Повышение требований к версии Python и типизации

Минимальная поддерживаемая версия Python повышалась поэтапно:

- **v3.0.0:** `Python >= 3.10` (было `Python >= 3.9`).
- **v4.0.0:** `Python >= 3.11` (актуальное требование для ветки 4.x: `requires-python = ">=3.11,<3.16"`).

Если ваш проект ещё использует Python 3.10, на версии `chutils` 3.x он поддерживается, однако для перехода на `4.x`
среду выполнения необходимо обновить до **Python 3.11** или выше. В кодовой базе библиотеки используются новые
синтаксические возможности Python (например, объединённые типы `int | str` вместо `Union[int, str]`).

### Отказ от `typing_extensions`:

- Пакет `typing-extensions` полностью удален из зависимостей `chutils`.
- Все импорты из `typing_extensions` (например, `TypeAlias`, `ParamSpec` и др.) в клиентском коде следует заменить на
  стандартные импорты из модуля `typing` стандартной библиотеки Python.

---

## 2. Унификация ошибок отсутствия зависимостей

При обращении к модулям, требующим неустановленные опциональные зависимости (extra-пакеты), тип выбрасываемого
исключения был изменен для повышения единообразия обработки ошибок.

- **Было:** Выбрасывалось стандартное исключение `RuntimeError` с сообщением о необходимости установки пакета.
- **Стало:** Выбрасывается специализированное исключение `OptionalDependencyError` (наследуемое от `ChutilsException`).

### Затронутые модули и функции:

- **`chutils.crypto`**: функции `encrypt_portable`, `decrypt_portable`, `encrypt_file`, `decrypt_file` (требуют
  `chutils[crypto]`).
- **`chutils.text`**: функция `is_significant_difference` (требует `chutils[text]`).
- **`chutils.config`**: функция `start_config_watcher` (требует `chutils[watch]`) и использование Pydantic-моделей в
  геттерах (требует `chutils[pydantic]`).
- **`chutils.secret_manager`**: провайдер `KeyringProvider` (требует `chutils[secrets]`).

### Что нужно изменить:

Если в вашем коде перехватывалось исключение `RuntimeError` для обработки отсутствующих библиотек, обновите его на
перехват `OptionalDependencyError` или базового `ChutilsException`:

```python
# Было (v2):
try:
    from chutils.crypto import encrypt_portable

    encrypt_portable("data", "seed")
except RuntimeError as e:
    print("Установите chutils[crypto]!")

# Стало (v3):
from chutils.exceptions import OptionalDependencyError

try:
    from chutils.crypto import encrypt_portable

    encrypt_portable("data", "seed")
except OptionalDependencyError as e:
    print(f"Ошибка: {e.message}")
    print(f"Совет: {e.hint}")
```

---

## 3. Удаление устаревших (Deprecated) переменных и функций в `chutils.config`

В рамках очистки публичного API перед релизом `3.0.0` были полностью удалены приватные глобальные переменные и функции
обратной совместимости, которые временно поддерживались с выдачей предупреждений `DeprecationWarning`.

### Удаленные приватные переменные модуля `config`:

- `config._BASE_DIR` — используйте публичную функцию `config.get_base_dir()`.
- `config._CONFIG_FILE_PATH` — используйте публичную функцию `config.get_config_file_path()`.
- `config._paths_initialized` — используйте публичную функцию `config.are_paths_initialized()`.
- `config._config_object` — используйте публичную функцию `config.get_config()`.
- `config._config_loaded` — используйте публичную функцию `config.is_config_loaded()`.
- `config._get_config_paths` — используйте публичные функции `config.get_config_paths()` или
  `config.get_all_config_paths()`.

### Удаленные функции:

- `config._initialize_paths()` — пути теперь инициализируются автоматически при первом вызове любого публичного геттера.
  Если в тестах или инфраструктурном коде вам необходимо вручную инициализировать пути, импортируйте внутренний менеджер
  конфигурации `_cm` и функцию поиска корня:
  ```python
  from chutils.config import _cm, find_project_root

  _cm.initialize_paths(find_project_root)
  ```
- `config._sync_legacy_state()` — синхронизация устаревшего глобального состояния больше не поддерживается.

При обращении к любым из этих удаленных атрибутов теперь будет выбрасываться стандартное исключение `AttributeError`.

---

## 4. Ограничение прямого доступа к внутреннему менеджеру `_cm`

Прямой импорт или доступ к менеджеру конфигурации `_cm` через `chutils.config._cm` теперь считается деталью внутренней
реализации.

- По возможности используйте только стабильный публичный API модуля `chutils.config` (`get_config_value`, `get_base_dir`
  и т.д.).
- Доступ к `_cm` сохранен для написания тестов и расширения возможностей библиотеки, однако при прямом использовании в
  бизнес-логике приложений рекомендуется мигрировать на официальный публичный интерфейс.

---

## 5. Перевод системного хранилища keyring в разряд опциональных зависимостей

Для предотвращения проблем сборки в изолированных окружениях (например, в Docker-контейнерах на Linux), библиотека
`keyring` была переведена в категорию дополнительных зависимостей.

### Что изменилось:

- Установка по умолчанию больше не включает пакет `keyring`. Для использования системного хранилища необходимо явно
  установить:
  `pip install chutils[secrets]` (или `pip install chutils[full]`).
- **Изящная деградация `SecretManager`:** Если пакет `keyring` отсутствует, класс `SecretManager` не падает с ошибкой, а
  автоматически отключает `KeyringProvider` и использует только Env и DotEnv провайдеры (переменные окружения и `.env`
  файлы).
- **Логирование и предупреждения:** При отсутствии `keyring` в логах будет выведено однократное предупреждение уровня
  `warning`. Его можно заглушить, если задать переменную окружения `CH_DISABLE_KEYRING_WARNING=true` или настроить
  соответствующее значение в конфигурации.
- **Изменение в CLI:** При отсутствии установленной зависимости `secrets` CLI-команды для управления секретами (
  `chutils secrets ...`) автоматически скрываются из справки `--help`. При попытке вызвать скрытую команду напрямую, CLI
  выбросит `CommandError` с сообщением о необходимости установки `chutils[secrets]`.

---

## 6. Строгий режим и унификация в Config API и SecretManager

В версии `3.0.0` оба API доступа к настройкам и секретам были унифицированы для поддержки строгого режима работы (
паттерн Fail-Fast).

### Что изменилось:

1. **Строгий режим в Config API**:
    - Во все геттеры конфигурации (`get_config_value`, `get_config_int`, `get_config_float`, `get_config_boolean`,
      `get_config_list`, `get_config_path`, `get_config_section`) добавлен необязательный параметр
      `required: bool = False`.
    - Если задан `required=True` и запрашиваемый ключ или секция отсутствуют в конфигурации (или равны `None`/пустой
      строке `""`), выбрасывается исключение `ConfigKeyNotFoundError` (наследуется от `ConfigError`).

2. **Строгий режим и унификация в SecretManager**:
    - В методы `get_secret` и `aget_secret` класса `SecretManager` добавлены параметры `fallback: Optional[str] = None`
      и `required: bool = False`.
    - Если задан `required=True` и секрет отсутствует в провайдерах, выбрасывается исключение `SecretNotFoundError` (
      наследуется от `SecretError`).
    - Добавлена новая CLI-подкоманда `chutils secrets get <key> [--service <name>] [--fallback <val>] [--required]`.

> [!NOTE]
> Все изменения полностью обратно совместимы. По умолчанию `required=False`, и при отсутствии данных геттеры тихо
> возвращают значение `fallback`.

### Примеры использования:

**Работа с Config API:**

```python
from chutils import get_config_value, get_config_int
from chutils.exceptions import ConfigKeyNotFoundError

# 1. Обычный режим (v2-совместимый)
port = get_config_int("Database", "missing_port", fallback=5432)  # 5432

# 2. Строгий режим (fail-fast)
try:
    host = get_config_value("Database", "host", required=True)
except ConfigKeyNotFoundError:
    print("Ошибка: хост базы данных не задан в конфигурации!")
```

**Работа с SecretManager:**

```python
from chutils.secret_manager import SecretManager
from chutils.exceptions import SecretNotFoundError

sm = SecretManager("my_app")

# 1. Использование fallback (как в Config API)
key = sm.get_secret("STRIPE_KEY", fallback="default_val")  # "default_val"

# 2. Строгий режим
try:
    key = sm.get_secret("STRIPE_KEY", required=True)
except SecretNotFoundError:
    print("Ошибка: обязательный ключ STRIPE_KEY не найден в хранилище!")
```

---

## 7. Переход на стандартные Exception Groups

В версии `3.0.0` класс группы исключений шины событий `EventBusExceptionGroup` был переведен на наследование от
стандартного класса `ExceptionGroup`, встроенного в Python 3.11+ (начиная с `chutils` 4.0.0 минимальная версия Python —
`3.11`, а бэкпорт `exceptiongroup` не используется).

### Что изменилось:

- **Базовый класс**: `EventBusExceptionGroup` наследуется от встроенного `ExceptionGroup` и `EventBusError`.
- **Перехват через `except*`**: Для перехвата отдельных типов ошибок из группы доступен встроенный синтаксис `except*`.
- **Полная обратная совместимость**: Традиционный перехват `except EventBusExceptionGroup as e:` и доступ к списку
  ошибок через `.exceptions` (в виде кортежа/списка) полностью сохранены.

### Примеры использования:

```python
from chutils.events import EventBus, ErrorStrategy
from chutils.exceptions import EventBusExceptionGroup

bus = EventBus(error_strategy=ErrorStrategy.COLLECT)

# При наличии ошибок публикации выбрасывается EventBusExceptionGroup

# Вариант 1. Традиционный перехват
try:
    bus.publish("my_event")
except EventBusExceptionGroup as e:
    for err in e.exceptions:
        print(f"Ошибка: {err}")

# Вариант 2. Использование except* (Python >= 3.11)
# try:
#     bus.publish("my_event")
# except* ValueError as eg:
#     print(f"Обработаны ошибки ValueError: {eg.exceptions}")
```

---

## 8. Миграция v3 → v4 (основные breaking changes v4.0.0)

### 8.1. Требование Python >= 3.11

В `chutils` 4.x минимальная поддерживаемая версия Python повышена до **3.11** (`requires-python = ">=3.11,<3.16"`).
Если проект на `chutils` 3.x работает на Python 3.10, перед обновлением до `4.x` обновите среду выполнения. Встроенный
`ExceptionGroup` и синтаксис `except*` доступны без бэкпорта.

### 8.2. Вынос браузерного антидетекта и биомеханики в библиотеку `browser-stealth`

Начиная с v4.0.0 функциональность маскировки браузеров (Playwright, nodriver, Selenium, WebDriver BiDi),
человекоподобного поведения (WindMouse и связанная биомеханика), менеджмента профилей и умного резолвера/пула прокси
вынесена в отдельную библиотеку
[browser-stealth](https://github.com/Chu4hel/browser-stealth).

- Замените импорты соответствующих возможностей из `chutils.scraping` / `chutils` на импорты из `browser-stealth`
  (`browser_stealth`, включая `browser_stealth.proxy.ProxyPool` и `browser_stealth.antidetect.AntidetectConfig`).
- При использовании интеграции с сессиями браузера в `chutils.http` (`from_browser_session`) зависимость
  `browser-stealth` нужна только при извлечении cookies/User-Agent из объекта браузера; без неё такое извлечение
  завершится ошибкой с подсказкой об установке. Передача словаря `{"cookies": ..., "user_agent": ...}` работает без
  `browser-stealth`.

### 8.3. Вынос решения капчи в библиотеку `pycaptcha-hub`

Клиенты и алгоритмы решения капчи (RuCaptcha, Anti-Captcha, CapMonster, GeeTest, reCAPTCHA Enterprise) вынесены в
отдельную библиотеку [pycaptcha-hub](https://github.com/Chu4hel/pycaptcha-hub).

- Импорты интеграций решения капчи из `chutils` следует заменить на импорты из `pycaptcha-hub` и установить библиотеку
  отдельно.

### 8.4. Что проверить при обновлении

1. Обновите среду до Python 3.11+.
2. Найдите в проекте импорты вынесенных модулей антидетекта/биомеханики/прокси/капчи и переведите их на
   `browser-stealth` и `pycaptcha-hub`.
3. Убедитесь, что новые зависимости добавлены в зависимости проекта и CI.


