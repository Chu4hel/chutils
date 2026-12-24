from typing import Self

from pydantic import BaseModel

class BaseEnvManifest(BaseModel):
    """Базовый манифест переменных окружения на базе Pydantic."""

    @classmethod
    def load(cls) -> Self: ...

def is_package_installed(package_name: str) -> bool: ...
def require_dependency(
    package_name: str,
    *,
    extra: str | None = None,
    hint: str | None = None,
    message: str | None = None,
    available: bool | None = None,
) -> None: ...
def has_pydantic() -> bool: ...
def has_rich() -> bool: ...
def has_watchdog() -> bool: ...
def is_rich_enabled() -> bool: ...
def is_otel_enabled() -> bool: ...

RICH_AVAILABLE: bool
PYDANTIC_AVAILABLE: bool
WATCHDOG_AVAILABLE: bool
JSON_LOGGER_AVAILABLE: bool
OTEL_AVAILABLE: bool
