import functools
import inspect
import threading
from collections.abc import Callable
from typing import Any

from .base import BaseCacheBackend
from .in_memory import InMemoryCacheBackend
from .utils import AsyncLockManager, LockManager, generate_cache_key

_default_backend: InMemoryCacheBackend[Any] = InMemoryCacheBackend()
"""Бэкенд кэширования в памяти по умолчанию."""

_sync_lock_manager = LockManager()
_async_lock_manager = AsyncLockManager()


def cache_with_ttl(
    ttl: float = 60,
    key_prefix: str = "",
    sliding: bool = True,
    backend: BaseCacheBackend[Any] | None = None,
    tags: list[str] | Callable[..., list[str] | str] | None = None,
    key_builder: Callable[[tuple[Any, ...], dict[str, Any]], str] | None = None,
    cache_none: bool = False,
) -> Callable[..., Any]:
    """
    Декоратор для кэширования результатов выполнения функций с поддержкой TTL.

    Декорированная функция получает дополнительные методы управления кэшем:
    * `invalidate(*args, **kwargs)` / `ainvalidate(*args, **kwargs)` — удаляет запись из кэша для указанных аргументов.
    * `invalidate_all()` / `ainvalidate_all()` — полностью очищает все записи этой функции.
    * `invalidate_tag(tag)` / `ainvalidate_tag(tag)` — сбрасывает все записи кэша, помеченные данным тегом.

    Args:
        ttl (float): Время жизни закэшированного значения в секундах. По умолчанию 60.
        key_prefix (str): Префикс для ключа кэша.
        sliding (bool): Если True, TTL продлевается при каждом успешном чтении из кэша.
        backend: Инстанс бэкенда для хранения (по умолчанию InMemoryCacheBackend).
        tags: Статические теги (list[str]) или вызываемый объект (callable), принимающий те же
              аргументы, что и декорируемая функция, и генерирующий тег или список тегов.
        key_builder: Опциональная функция построения ключа из (args, kwargs).
        cache_none: Если True, результат None тоже считается попаданием в кэш
            (проверяется через exists/aexists бэкенда).

    Returns:
        Callable: Обернутая функция со встроенными методами инвалидации.
    """
    cache: BaseCacheBackend[Any] = backend or _default_backend

    def _resolve_tags(
        args: tuple[Any, ...], kwargs: dict[str, Any]
    ) -> list[str] | None:
        if not tags:
            return None
        if callable(tags):
            try:
                res = tags(*args, **kwargs)
            except Exception:
                return None
            if isinstance(res, str):
                return [res]
            elif isinstance(res, (list, tuple, set)):
                return [str(x) for x in res]
            elif res is None:
                return None
            return [str(res)]
        elif isinstance(tags, (list, tuple, set)):
            return [str(x) for x in tags]
        elif isinstance(tags, str):
            return [tags]
        return [str(tags)]

    def decorator(func: Callable[..., Any]) -> Callable[..., Any]:
        func_name = f"{func.__module__}.{func.__name__}"
        is_async = inspect.iscoroutinefunction(func)
        generated_keys: set[str] = set()
        key_generations: dict[str, int] = {}
        state_lock = threading.Lock()

        def _build_key(args: tuple[Any, ...], kwargs: dict[str, Any]) -> str:
            if key_builder is not None:
                return key_builder(args, kwargs)
            return generate_cache_key(func_name, args, kwargs, prefix=key_prefix)

        def _track_key(key: str) -> None:
            with state_lock:
                generated_keys.add(key)

        def _generation_for(key: str) -> int:
            with state_lock:
                return key_generations.get(key, 0)

        def _bump_generation(key: str) -> None:
            with state_lock:
                key_generations[key] = key_generations.get(key, 0) + 1

        def _bump_all_generations() -> None:
            with state_lock:
                for key in generated_keys:
                    key_generations[key] = key_generations.get(key, 0) + 1

        def _untrack_key(key: str) -> None:
            with state_lock:
                generated_keys.discard(key)

        def _pop_tracked_keys() -> list[str]:
            with state_lock:
                keys = list(generated_keys)
                generated_keys.clear()
                for key in keys:
                    key_generations[key] = key_generations.get(key, 0) + 1
                return keys

        if is_async:

            @functools.wraps(func)
            async def wrapper(*args: Any, **kwargs: Any) -> Any:
                key = _build_key(args, kwargs)
                _track_key(key)
                resolved_tags = _resolve_tags(args, kwargs)

                # 1. Пробуем получить из кэша
                present, value = await cache.aget_with_presence(key)
                if value is not None or (cache_none and present):
                    if sliding and value is not None:
                        await cache.aset(key, value, ttl=ttl, tags=resolved_tags)
                    return value

                # 2. Защита от Stampede (асинхронная блокировка на ключ)
                lock = _async_lock_manager.get_lock(key)
                async with lock:
                    # Double-checked locking
                    present, value = await cache.aget_with_presence(key)
                    if value is not None or (cache_none and present):
                        return value

                    # 3. Вычисляем значение
                    generation = _generation_for(key)
                    result = await func(*args, **kwargs)

                    # 4. Сохраняем в кэш, если ключ не инвалидировали во время вычисления
                    if _generation_for(key) == generation:
                        await cache.aset(key, result, ttl=ttl, tags=resolved_tags)
                    return result
        else:

            @functools.wraps(func)
            def wrapper(*args: Any, **kwargs: Any) -> Any:
                key = _build_key(args, kwargs)
                _track_key(key)
                resolved_tags = _resolve_tags(args, kwargs)

                # 1. Пробуем получить из кэша
                present, value = cache.get_with_presence(key)
                if value is not None or (cache_none and present):
                    if sliding and value is not None:
                        cache.set(key, value, ttl=ttl, tags=resolved_tags)
                    return value

                # 2. Защита от Stampede (синхронная блокировка на ключ)
                lock = _sync_lock_manager.get_lock(key)
                with lock:
                    # Double-checked locking
                    present, value = cache.get_with_presence(key)
                    if value is not None or (cache_none and present):
                        return value

                    # 3. Вычисляем значение
                    generation = _generation_for(key)
                    result = func(*args, **kwargs)

                    # 4. Сохраняем в кэш, если ключ не инвалидировали во время вычисления
                    if _generation_for(key) == generation:
                        cache.set(key, result, ttl=ttl, tags=resolved_tags)
                    return result

        # Внедрение методов инвалидации
        def invalidate(*args: Any, **kwargs: Any) -> bool:
            key = _build_key(args, kwargs)
            _bump_generation(key)
            deleted = cache.delete(key)
            _untrack_key(key)
            return bool(deleted)

        async def ainvalidate(*args: Any, **kwargs: Any) -> bool:
            key = _build_key(args, kwargs)
            _bump_generation(key)
            deleted = await cache.adelete(key)
            _untrack_key(key)
            return bool(deleted)

        def invalidate_all() -> None:
            for key in _pop_tracked_keys():
                cache.delete(key)

        async def ainvalidate_all() -> None:
            for key in _pop_tracked_keys():
                await cache.adelete(key)

        def invalidate_tag(tag: str) -> None:
            _bump_all_generations()
            cache.invalidate_tag(tag)

        async def ainvalidate_tag(tag: str) -> None:
            _bump_all_generations()
            await cache.ainvalidate_tag(tag)

        wrapper.invalidate = invalidate  # type: ignore
        wrapper.ainvalidate = ainvalidate  # type: ignore
        wrapper.invalidate_all = invalidate_all  # type: ignore
        wrapper.ainvalidate_all = ainvalidate_all  # type: ignore
        wrapper.invalidate_tag = invalidate_tag  # type: ignore
        wrapper.ainvalidate_tag = ainvalidate_tag  # type: ignore

        return wrapper

    return decorator
