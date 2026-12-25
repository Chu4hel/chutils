from abc import ABC, abstractmethod
from typing import Any, Generic, TypeVar, cast

T = TypeVar("T")

_MISSING = object()
"""Уникальный маркер отсутствия ключа, отличающий его от сохранённого None."""


class BaseCacheBackend(ABC, Generic[T]):
    """
    Базовый абстрактный класс для всех бэкендов кэширования.

    Определяет единый интерфейс для синхронных и асинхронных операций.
    """

    @abstractmethod
    def get(self, key: str, default: T | None = None) -> T | None:
        """
        Получить значение из кэша.

        Args:
            key (str): Ключ кэша.
            default: Значение по умолчанию, если ключ не найден или просрочен.

        Returns:
            Значение, default или None, если ключ не найден или просрочен.
        """

    def get_with_presence(self, key: str) -> tuple[bool, T | None]:
        """Возвращает значение и признак наличия записи одним согласованным чтением.

        Базовая реализация передаёт в ``get`` уникальный default-маркер, чтобы
        отличить отсутствие ключа от сохранённого ``None``. Бэкенд, который не
        поддерживает такой default, должен переопределить этот метод.

        Args:
            key: Ключ кэша.

        Returns:
            Кортеж (запись присутствует, значение). Для сохранённого ``None``
            возвращается ``(True, None)``.
        """
        value = self.get(key, default=cast("T | None", _MISSING))
        if value is _MISSING:
            return False, None
        if value is None:
            try:
                present = bool(self.exists(key))
            except Exception:
                present = True
            return present, None
        return True, value

    @abstractmethod
    def set(
        self,
        key: str,
        value: T,
        ttl: float | None = None,
        tags: list[str] | None = None,
    ) -> bool:
        """
        Сохранить значение в кэше.

        Args:
            key (str): Ключ кэша.
            value: Значение для сохранения.
            ttl (Optional[float]): Время жизни в секундах. Если None, используется вечное хранение.
            tags (Optional[list[str]]): Список тегов для связывания с ключом.

        Returns:
            True, если значение успешно сохранено.
        """

    @abstractmethod
    def delete(self, key: str) -> bool:
        """
        Удалить ключ из кэша.

        Args:
            key (str): Ключ кэша.

        Returns:
            True, если ключ существовал и был удалён.
        """

    @abstractmethod
    def exists(self, key: str) -> bool:
        """
        Проверить наличие ключа в кэше.

        Args:
            key (str): Ключ кэша.

        Returns:
            bool: True, если ключ существует и не просрочен.
        """

    @abstractmethod
    def clear(self) -> bool:
        """
        Очистить весь кэш.

        Returns:
            True при успешной очистке.
        """

    @abstractmethod
    def invalidate_tag(self, tag: str) -> None:
        """
        Удалить все ключи, связанные с указанным тегом.

        Args:
            tag (str): Тег для инвалидации.
        """

    def normalize_for_comparison(self, value: Any) -> Any:
        """Возвращает значение в представлении backend для сравнения.

        Args:
            value: Исходное значение.

        Returns:
            Значение после сериализации и обратного преобразования, если
            backend сериализует данные, иначе исходное значение.
        """
        return value

    # --- Асинхронные методы (по умолчанию вызывают синхронные) ---

    async def aget(self, key: str, default: T | None = None) -> T | None:
        """Асинхронное получение значения из кэша.

        Args:
            key: Ключ кэша.
            default: Значение по умолчанию, если ключ не найден или просрочен.

        Returns:
            Значение, default или None, если ключ не найден или просрочен.
        """
        return self.get(key, default=default)

    async def aget_with_presence(self, key: str) -> tuple[bool, T | None]:
        """Асинхронно возвращает значение и признак наличия записи.

        Базовая реализация передаёт в ``aget`` уникальный default-маркер, чтобы
        получить наличие и значение одним чтением. Бэкенд, который не
        поддерживает такой default, должен переопределить этот метод.

        Args:
            key: Ключ кэша.

        Returns:
            Кортеж (запись присутствует, значение).
        """
        value = await self.aget(key, default=cast("T | None", _MISSING))
        if value is _MISSING:
            return False, None
        if value is None:
            try:
                present = bool(await self.aexists(key))
            except Exception:
                present = True
            return present, None
        return True, value

    async def aset(
        self,
        key: str,
        value: T,
        ttl: float | None = None,
        tags: list[str] | None = None,
    ) -> bool:
        """Асинхронное сохранение значения в кэше.

        Args:
            key: Ключ кэша.
            value: Значение для сохранения.
            ttl: Время жизни в секундах.
            tags: Список тегов для связывания с ключом.

        Returns:
            True, если значение успешно сохранено.
        """
        return self.set(key, value, ttl, tags)

    async def adelete(self, key: str) -> bool:
        """Асинхронное удаление значения из кэша.

        Args:
            key: Ключ кэша.

        Returns:
            True, если ключ существовал и был удалён.
        """
        return self.delete(key)

    async def aexists(self, key: str) -> bool:
        """Асинхронная проверка наличия ключа в кэше.

        Args:
            key: Ключ кэша.

        Returns:
            True, если ключ существует и не просрочен, иначе False.
        """
        return self.exists(key)

    async def aclear(self) -> bool:
        """Асинхронная очистка кэша.

        Returns:
            True при успешной очистке.
        """
        return self.clear()

    async def ainvalidate_tag(self, tag: str) -> None:
        """Асинхронное удаление всех ключей, связанных с указанным тегом.

        Args:
            tag: Тег для инвалидации.
        """
        self.invalidate_tag(tag)
