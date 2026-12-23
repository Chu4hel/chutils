from __future__ import annotations

from chutils.logger import get_logger

logger = get_logger("chutils.secret_manager.providers")
"""Логгер для провайдеров секретов, инициализируемый лениво при первом запросе."""


from .aws import AWSSecretManagerProvider
from .base import SecretProvider
from .dotenv import DotEnvProvider
from .env import EnvProvider
from .gcp import GCPSecretManagerProvider
from .keyring_provider import KeyringProvider

# Expose keyring for mock compatibility in tests
try:
    import keyring  # chutils: ignore[ChutilsIntegrationRule]

    KEYRING_AVAILABLE = True
except ImportError:
    keyring = None  # type: ignore
    KEYRING_AVAILABLE = False

__all__ = [
    "KEYRING_AVAILABLE",
    "AWSSecretManagerProvider",
    "DotEnvProvider",
    "EnvProvider",
    "GCPSecretManagerProvider",
    "KeyringProvider",
    "SecretProvider",
    "keyring",
]
