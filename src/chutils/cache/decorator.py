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
_PRESENCE_MISSING = object()
"""Уникальный маркер промаха для duck-typed кэшей без get_with_presence."""


def _get_with_presence(cache: Any, key: str) -> tuple[bool, Any]:
    """Возвращает значение и признак наличия, поддерживая duck-typed кэши.

    Если у кэша нет ``get_with_presence``, используется уникальный default-маркер:
    это позволяет отличить промах от сохранённого ``None`` без отдельной
    проверки ``exists``, которая могла бы увидеть конкурентную запись.

    Args:
        cache: Экземпляр кэша (BaseCacheBackend или совместимый объект).
        key: Ключ кэша.

    Returns:
        Кортеж (запись присутствует, значение).
    """
    getter = getattr(cache, "get_with_presence", None)
    if callable(getter):
        result: tuple[bool, Any] = getter(key)
        return bool(result[0]), result[1]
    try:
        value = cache.get(key, _PRESENCE_MISSING)
    except TypeError:
        value = cache.get(key)
        if value is not None:
            return True, value
        exists = getattr(cache, "exists", None)
        present = bool(exists(key)) if callable(exists) else False
        return present, None
    if value is _PRESENCE_MISSING:
        return False, None
    return True, value


async def _aget_with_presence(cache: Any, key: str) -> tuple[bool, Any]:
    """Асинхронно возвращает значение и признак наличия для любого кэша.

    Args:
        cache: Экземпляр кэша (BaseCacheBackend или совместимый объект).
        key: Ключ кэша.

    Returns:
        Кортеж (запись присутствует, значение).
    """
    getter = getattr(cache, "aget_with_presence", None)
    if callable(getter):
        result: tuple[bool, Any] = await getter(key)
        return bool(result[0]), result[1]
    aget = getattr(cache, "aget", None)
    if callable(aget):
        try:
            value = await aget(key, _PRESENCE_MISSING)
        except TypeError:
            value = await aget(key)
            if value is not None:
                return True, value
            aexists = getattr(cache, "aexists", None)
            if callable(aexists):
                return bool(await aexists(key)), None
            exists = getattr(cache, "exists", None)
            present = bool(exists(key)) if callable(exists) else False
            return present, None
        if value is _PRESENCE_MISSING:
            return False, None
        return True, value
    return _get_with_presence(cache, key)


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
            (проверяется через get_with_presence/aget_with_presence бэкенда,
            а для duck-typed кэшей без этих методов — через get/aget и
            exists/aexists).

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
        tracked_versions: dict[str, int] = {}
        active_counts: dict[str, int] = {}
        active_generations: dict[str, int] = {}
        active_key_tags: dict[str, set[str]] = {}
        state_lock = threading.Lock()
        version_counter = 0

        def _next_version() -> int:
            nonlocal version_counter
            version_counter += 1
            return version_counter

        def _build_key(args: tuple[Any, ...], kwargs: dict[str, Any]) -> str:
            if key_builder is not None:
                return key_builder(args, kwargs)
            return generate_cache_key(func_name, args, kwargs, prefix=key_prefix)

        def _track_key(key: str) -> None:
            with state_lock:
                generated_keys.add(key)
                tracked_versions[key] = _next_version()

        def _mark_key_written(key: str) -> None:
            with state_lock:
                generated_keys.add(key)
                tracked_versions[key] = _next_version()

        def _tracked_version(key: str) -> int | None:
            with state_lock:
                return tracked_versions.get(key)

        def _untrack_key_if_version(
            key: str, version: int | None
        ) -> None:
            if version is None:
                return
            with state_lock:
                if tracked_versions.get(key) != version:
                    return
                generated_keys.discard(key)
                tracked_versions.pop(key, None)

        def _begin_computation(
            key: str, resolved_tags: list[str] | None
        ) -> int:
            """Регистрирует активное вычисление и возвращает его поколение."""
            with state_lock:
                active_counts[key] = active_counts.get(key, 0) + 1
                key_tags = active_key_tags.setdefault(key, set())
                if resolved_tags:
                    key_tags.update(resolved_tags)
                return active_generations.get(key, 0)

        def _end_computation(key: str) -> None:
            """Снимает регистрацию вычисления и освобождает маркер поколения."""
            with state_lock:
                remaining = active_counts.get(key, 0) - 1
                if remaining > 0:
                    active_counts[key] = remaining
                    return
                active_counts.pop(key, None)
                active_generations.pop(key, None)
                active_key_tags.pop(key, None)

        def _generation_is_current(key: str, generation: int) -> bool:
            with state_lock:
                return active_generations.get(key, 0) == generation

        def _invalidate_generation(key: str) -> None:
            with state_lock:
                if active_counts.get(key, 0) > 0:
                    active_generations[key] = (
                        active_generations.get(key, 0) + 1
                    )

        def _prepare_invalidate_all() -> list[tuple[str, int]]:
            """Повышает поколения активных вычислений и снимает снимок ключей."""
            with state_lock:
                for active_key in active_counts:
                    active_generations[active_key] = (
                        active_generations.get(active_key, 0) + 1
                    )
                return [
                    (key, tracked_versions.get(key, 0))
                    for key in generated_keys
                ]

        def _invalidate_tag_generations(tag: str) -> None:
            """Повышает поколения только активных вычислений с данным тегом."""
            with state_lock:
                for key, key_tags in active_key_tags.items():
                    if tag in key_tags and active_counts.get(key, 0) > 0:
                        active_generations[key] = (
                            active_generations.get(key, 0) + 1
                        )

        def _prepare_clear() -> dict[str, int]:
            """Повышает поколения активных вычислений и снимает снимок учёта."""
            with state_lock:
                for active_key in active_counts:
                    active_generations[active_key] = (
                        active_generations.get(active_key, 0) + 1
                    )
                return dict(tracked_versions)

        def _finish_clear(versions: dict[str, int]) -> None:
            """Снимает с учёта только ключи, не перезаписанные после снимка."""
            with state_lock:
                for key, version in versions.items():
                    if tracked_versions.get(key) != version:
                        continue
                    generated_keys.discard(key)
                    tracked_versions.pop(key, None)

        def _normalize_for_compare(value: Any) -> Any:
            """Приводит значение к представлению, которое вернёт backend."""
            try:
                return cache.normalize_for_comparison(value)
            except Exception:
                return value

        def _same_written_value(
            present: bool, current: Any, written: Any
        ) -> bool:
            """Проверяет, что текущая запись соответствует нашей записи."""
            if not present:
                return False
            if written is None:
                return current is None
            if current is written:
                return True
            try:
                return bool(
                    _normalize_for_compare(current)
                    == _normalize_for_compare(written)
                )
            except Exception:
                return False

        def _write_if_current_sync(
            key: str,
            result: Any,
            generation: int,
            resolved_tags: list[str] | None,
        ) -> None:
            if not _generation_is_current(key, generation):
                return
            cache.set(key, result, ttl=ttl, tags=resolved_tags)
            _mark_key_written(key)
            if not _generation_is_current(key, generation):
                present, current = _get_with_presence(cache, key)
                if _same_written_value(present, current, result):
                    cache.delete(key)

        async def _write_if_current_async(
            key: str,
            result: Any,
            generation: int,
            resolved_tags: list[str] | None,
        ) -> None:
            if not _generation_is_current(key, generation):
                return
            try:
                await cache.aset(key, result, ttl=ttl, tags=resolved_tags)
                _mark_key_written(key)
            except BaseException:
                if not _generation_is_current(key, generation):
                    try:
                        present, current = await _aget_with_presence(cache, key)
                        if _same_written_value(present, current, result):
                            await cache.adelete(key)
                    except Exception:
                        pass
                raise
            if not _generation_is_current(key, generation):
                present, current = await _aget_with_presence(cache, key)
                if _same_written_value(present, current, result):
                    await cache.adelete(key)

        if is_async:

            @functools.wraps(func)
            async def wrapper(*args: Any, **kwargs: Any) -> Any:
                key = _build_key(args, kwargs)
                _track_key(key)
                resolved_tags = _resolve_tags(args, kwargs)

                # 1. Пробуем получить из кэша
                present, value = await _aget_with_presence(cache, key)
                if value is not None or (cache_none and present):
                    if sliding and value is not None:
                        await cache.aset(key, value, ttl=ttl, tags=resolved_tags)
                    return value

                # 2. Защита от Stampede (асинхронная блокировка на ключ)
                lock = _async_lock_manager.get_lock(key)
                async with lock:
                    # Double-checked locking
                    present, value = await _aget_with_presence(cache, key)
                    if value is not None or (cache_none and present):
                        return value

                    # 3. Вычисляем значение и регистрируем поколение
                    generation = _begin_computation(key, resolved_tags)
                    try:
                        result = await func(*args, **kwargs)

                        # 4. Сохраняем в кэш, если ключ не инвалидировали
                        await _write_if_current_async(
                            key, result, generation, resolved_tags
                        )
                        return result
                    finally:
                        _end_computation(key)
        else:

            @functools.wraps(func)
            def wrapper(*args: Any, **kwargs: Any) -> Any:
                key = _build_key(args, kwargs)
                _track_key(key)
                resolved_tags = _resolve_tags(args, kwargs)

                # 1. Пробуем получить из кэша
                present, value = _get_with_presence(cache, key)
                if value is not None or (cache_none and present):
                    if sliding and value is not None:
                        cache.set(key, value, ttl=ttl, tags=resolved_tags)
                    return value

                # 2. Защита от Stampede (синхронная блокировка на ключ)
                lock = _sync_lock_manager.get_lock(key)
                with lock:
                    # Double-checked locking
                    present, value = _get_with_presence(cache, key)
                    if value is not None or (cache_none and present):
                        return value

                    # 3. Вычисляем значение и регистрируем поколение
                    generation = _begin_computation(key, resolved_tags)
                    try:
                        result = func(*args, **kwargs)

                        # 4. Сохраняем в кэш, если ключ не инвалидировали
                        _write_if_current_sync(
                            key, result, generation, resolved_tags
                        )
                        return result
                    finally:
                        _end_computation(key)

        # Внедрение методов инвалидации
        def invalidate(*args: Any, **kwargs: Any) -> bool:
            key = _build_key(args, kwargs)
            version = _tracked_version(key)
            _invalidate_generation(key)
            deleted = cache.delete(key)
            _untrack_key_if_version(key, version)
            return bool(deleted)

        async def ainvalidate(*args: Any, **kwargs: Any) -> bool:
            key = _build_key(args, kwargs)
            version = _tracked_version(key)
            _invalidate_generation(key)
            deleted = await cache.adelete(key)
            _untrack_key_if_version(key, version)
            return bool(deleted)

        def invalidate_all() -> None:
            for key, version in _prepare_invalidate_all():
                cache.delete(key)
                _untrack_key_if_version(key, version)

        async def ainvalidate_all() -> None:
            for key, version in _prepare_invalidate_all():
                await cache.adelete(key)
                _untrack_key_if_version(key, version)

        def invalidate_tag(tag: str) -> None:
            _invalidate_tag_generations(tag)
            cache.invalidate_tag(tag)

        async def ainvalidate_tag(tag: str) -> None:
            _invalidate_tag_generations(tag)
            await cache.ainvalidate_tag(tag)

        wrapper.invalidate = invalidate  # type: ignore
        wrapper.ainvalidate = ainvalidate  # type: ignore
        wrapper.invalidate_all = invalidate_all  # type: ignore
        wrapper.ainvalidate_all = ainvalidate_all  # type: ignore
        wrapper.invalidate_tag = invalidate_tag  # type: ignore
        wrapper.ainvalidate_tag = ainvalidate_tag  # type: ignore
        wrapper._prepare_clear = _prepare_clear  # type: ignore
        wrapper._finish_clear = _finish_clear  # type: ignore

        return wrapper

    return decorator
