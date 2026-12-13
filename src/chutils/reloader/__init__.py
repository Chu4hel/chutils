"""Пакет горячей перезагрузки chutils.reloader.

Предоставляет сервисы In-Memory Hot-Swap, топологического разрешения зависимостей
модулей и безопасного Graceful Restart процесса приложения.
"""

from chutils.reloader.manager import HotReloadManager, wait_for_port_free
from chutils.reloader.models import ReloadReport, ReloadStrategy
from chutils.reloader.resolver import ModuleDependencyResolver
from chutils.reloader.restarter import ProcessRestarter
from chutils.reloader.state_store import RestartStateStore
from chutils.reloader.swapper import InMemorySnapshot, InMemorySwapper
from chutils.reloader.transaction import (
    HealingTransactionTracker,
    ReloadTransactionTracker,
)

__all__ = [
    "HealingTransactionTracker",
    "HotReloadManager",
    "InMemorySnapshot",
    "InMemorySwapper",
    "ModuleDependencyResolver",
    "ProcessRestarter",
    "ReloadReport",
    "ReloadStrategy",
    "ReloadTransactionTracker",
    "RestartStateStore",
    "wait_for_port_free",
]
