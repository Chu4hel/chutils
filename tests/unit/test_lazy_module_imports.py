"""Тесты общего механизма ленивых импортов chutils (E6)."""

from __future__ import annotations

import pytest

import chutils
from chutils import config, logger


def test_root_lazy_exports_and_dir() -> None:
    """Корневой пакет лениво загружает атрибуты и отражает их в dir()."""
    attributes = dir(chutils)

    assert "HttpClient" in attributes
    assert "get_config" in attributes
    assert "init" in attributes
    assert chutils.HttpClient.__name__ == "HttpClient"
    assert chutils.http.__name__ == "chutils.http"


def test_logger_lazy_exports_and_dir() -> None:
    """Пакет logger использует общий ленивый загрузчик."""
    attributes = dir(logger)

    assert "get_logger" in attributes
    assert "LogLevel" in attributes
    assert wrapper_callable(logger.get_logger)
    assert logger.LogLevel.__name__ == "LogLevel"


def wrapper_callable(value: object) -> bool:
    """Проверяет, что значение вызываемое.

    Args:
        value: Проверяемое значение.

    Returns:
        True, если объект можно вызвать.
    """
    return callable(value)


def test_config_lazy_exports_and_dir() -> None:
    """Пакет config хранит карту ленивых импортов на уровне модуля."""
    attributes = dir(config)

    assert "_LAZY_MAPPING" in attributes
    assert "generate_yaml_template" in config._LAZY_MAPPING
    assert "generate_yaml_template" in attributes
    assert "get_config" in attributes
    assert callable(config.generate_yaml_template)


@pytest.mark.parametrize("module", [chutils, logger, config])
def test_unknown_lazy_attribute_raises(module: object) -> None:
    """Обращение к неизвестному атрибуту поднимает AttributeError.

    Args:
        module: Проверяемый модуль пакета.
    """
    with pytest.raises(AttributeError, match="has no attribute 'no_such_lazy_attr'"):
        getattr(module, "no_such_lazy_attr")
