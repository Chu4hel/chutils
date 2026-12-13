"""
Модуль chutils.store — Абстракция Key-Value хранилища.
"""

from __future__ import annotations

from .backends.base import BaseStoreBackend as BaseStoreBackend
from .backends.memory import MemoryStore as MemoryStore
from .manager import JSONSerializer as JSONSerializer
from .manager import PickleSecurityError as PickleSecurityError
from .manager import PickleSerializer as PickleSerializer
from .manager import RawSerializer as RawSerializer
from .manager import StoreManager as StoreManager

__all__ = [
    "BaseStoreBackend",
    "JSONSerializer",
    "MemoryStore",
    "PickleSecurityError",
    "PickleSerializer",
    "RawSerializer",
    "StoreManager",
]
