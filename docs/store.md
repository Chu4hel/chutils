# chutils.store — Абстракция Key-Value хранилища

Модуль `chutils.store` предоставляет универсальный единый интерфейс для работы с Key-Value хранилищами (Memory, Redis,
Memcached) с прозрачной сериализацией, поддержкой TTL, авто-префиксов, метрик, трассировки и декоратором кэширования
`@store_cache`.

---

## 1. Основные концепции

- **`BaseStoreBackend`**: Абстрактный базовый класс бэкендов.
- **`MemoryStore`**: Потокобезопасное in-memory хранилище (работает без внешних зависимостей).
- **`RedisStore`**: Бэкенд для Redis (требует опциональный пакет `redis`).
- **`MemcachedStore`**: Бэкенд для Memcached (требует `pymemcache` / `aiomemcache`).
- **`StoreManager`**: Единый менеджер для выполнения синхронных и асинхронных операций с поддержкой сериализации (
  `json`, `pickle`, `raw`).
- **`@store_cache`**: Декоратор для прозрачного кэширования вызовов синхронных и асинхронных функций.

---

## 2. Использование StoreManager

### Синхронное использование:

```python
from chutils.store import StoreManager, MemoryStore

# Создание менеджера с in-memory бэкендом
store = StoreManager(backend=MemoryStore(), serializer="json", prefix="app:")

# Сохранение и чтение
store.set("user:1", {"name": "Alice", "role": "admin"}, ttl=3600)
user = store.get("user:1")
print(user["name"])  # "Alice"

# Проверка существования и удаление
if store.exists("user:1"):
    store.delete("user:1")
```

### Асинхронное использование:

```python
import asyncio
from chutils import RedisStore
from chutils.store import StoreManager


async def main():
    # Инициализация Redis бэкенда
    store = StoreManager(
        backend=RedisStore(url="redis://localhost:6379/0"), serializer="json"
    )

    await store.aset("session:token123", {"user_id": 42}, ttl=300)
    data = await store.aget("session:token123")
    print(data)

    await store.adelete("session:token123")


asyncio.run(main())
```

---

## 3. Декоратор кэширования `@store_cache`

```python
from chutils import store_cache
from chutils.store import StoreManager

store = StoreManager()


@store_cache(store=store, ttl=120)
def fetch_heavy_data(item_id: int) -> dict:
    # Тяжелое вычисление или запрос к БД
    return {"id": item_id, "status": "active"}


# Первый вызов — выполнение функции
res1 = fetch_heavy_data(10)

# Второй вызов — быстрая отдача из кэша
res2 = fetch_heavy_data(10)

# Ручная инвалидация конкретного вызова
fetch_heavy_data.invalidate(10)
```

Результат `None` также кэшируется: декоратор `@store_cache` использует `cache_with_ttl(..., cache_none=True)`, поэтому
повторный вызов с теми же аргументами вернёт сохранённый `None`, не выполняя функцию. Для удаления отдельной записи
используйте `invalidate(...)` (или `ainvalidate(...)` для асинхронных функций). Инвалидация и `clear()`/`aclear()`
учитывают поколение ключей: результат вычисления, начатого до инвалидации, не записывается после неё. Если один и тот же
`StoreManager` используется несколькими функциями `@store_cache`, `clear()`/`aclear()` сбрасывает поколения только
вычислений, отслеживаемых вызывающей обёрткой, поэтому вычисление другой функции может записать результат после очистки.
Методы `clear()`/`aclear()` очищают **всё хранилище**, включая данные Redis вне заданного префикса, — применяйте их с
осторожностью. Если `clear()`/`aclear()` вернул `False`, выбросил исключение или был отменён до очистки, учёт ключей
сохраняется, чтобы `invalidate_all()`/`ainvalidate_all()` могли повторить удаление. Версии ключей уникальны и не
переиспользуются после снятия с учёта; проверка принадлежности записи при компенсации учитывает сериализатор backend
через round-trip: для JSON `tuple`/`list` и ключи словаря `None`/`bool` сравниваются после преобразования (например,
`None` становится `"null"`), а для backend без сериализации сохраняется точное сравнение (`tuple` и `list`
различаются). При `serializer="raw"` для `MemoryStore` сохранённый `None` считается
присутствующей записью: `get_with_presence(...)` возвращает `(True, None)`, а `get(...)` — сохранённый `None`. Для
`MemcachedStore` асинхронная запись `None` может преобразовываться в `b'None'`, и `aget_with_presence` вернёт
`(True, b'None')`; выбирайте сериализатор, сохраняющий `None` (например, `json` или `pickle`), либо учитывайте поведение
конкретного backend.

---

## 4. Конфигурация через `StoreManager.from_config()`

Секция `[tool.chutils.store]` в `pyproject.toml` кодом `chutils` не читается — конфигурацию
нужно передать программно в `StoreManager.from_config({...})`:

```python
from chutils.store import StoreManager

store = StoreManager.from_config(
    {
        "backend": "redis",
        "url": "redis://localhost:6379/0",
        "serializer": "json",
        "prefix": "prod:",
    }
)
```

Поддерживаемые значения `backend`: `"memory"` (по умолчанию), `"redis"` (используется `url`)
и `"memcached"` (используются `host` и `port`).
