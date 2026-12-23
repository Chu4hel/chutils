"""Контрактные тесты протоколов провайдеров конфигурации и секретов."""

from __future__ import annotations

import inspect
from typing import Any

import pytest

from chutils.config.providers import (
    ConfigProvider,
    JsonConfigProvider,
    YamlConfigProvider,
)
from chutils.secret_manager.providers import (
    EnvProvider,
    KeyringProvider,
    SecretProvider,
)
from chutils.typing import ConfigProviderProtocol, SecretProviderProtocol


def _assert_same_parameters(left: Any, right: Any, methods: list[str]) -> None:
    for method_name in methods:
        left_sig = inspect.signature(getattr(left, method_name))
        right_sig = inspect.signature(getattr(right, method_name))
        assert list(left_sig.parameters) == list(right_sig.parameters)
        assert [p.kind for p in left_sig.parameters.values()] == [
            p.kind for p in right_sig.parameters.values()
        ]
        assert [p.default for p in left_sig.parameters.values()] == [
            p.default for p in right_sig.parameters.values()
        ]


def test_secret_provider_protocol_matches_abc_signatures() -> None:
    _assert_same_parameters(SecretProvider, SecretProviderProtocol, ["get", "set", "delete"])
    assert not hasattr(SecretProviderProtocol, "get_secret")
    assert not hasattr(SecretProviderProtocol, "set_secret")
    assert not hasattr(SecretProviderProtocol, "delete_secret")


def test_secret_provider_to_protocol_methods_are_compatible() -> None:
    assert list(inspect.signature(SecretProvider.get).parameters) == [
        "self",
        "key",
        "service_name",
    ]
    assert list(inspect.signature(SecretProviderProtocol.get).parameters) == [
        "self",
        "key",
        "service_name",
    ]


def test_secret_provider_implementations_satisfy_protocol() -> None:
    assert isinstance(EnvProvider(), SecretProviderProtocol)
    assert isinstance(KeyringProvider(disable_keyring=True), SecretProviderProtocol)


def test_config_provider_protocol_matches_abc_signatures() -> None:
    _assert_same_parameters(ConfigProvider, ConfigProviderProtocol, ["load", "save"])


def test_config_provider_implementations_satisfy_protocol() -> None:
    assert isinstance(YamlConfigProvider(), ConfigProviderProtocol)
    assert isinstance(JsonConfigProvider(), ConfigProviderProtocol)


def test_config_provider_protocol_marked_deprecated() -> None:
    assert ConfigProviderProtocol.__doc__ is not None
    assert "Устарел" in ConfigProviderProtocol.__doc__


@pytest.mark.parametrize("method_name", ["get", "set", "delete"])
def test_secret_provider_protocol_requires_all_methods(method_name: str) -> None:
    assert hasattr(SecretProviderProtocol, method_name)
