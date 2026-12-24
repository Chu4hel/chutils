"""Тесты ленивого хелпера get_logger."""

from __future__ import annotations

import threading
from typing import Any
from unittest.mock import MagicMock, patch

import pytest

from chutils.logger import ChutilsLogger, LazyLogger, get_logger


class _DummyLogger:
    """Минимальная заглушка логгера для проверки делегирования."""

    def __init__(self) -> None:
        self.propagate = False
        self.calls: list[tuple[tuple[Any, ...], dict[str, Any]]] = []

    def warning(self, *args: Any, **kwargs: Any) -> None:
        """Запоминает вызов warning."""
        self.calls.append((args, kwargs))


def test_get_logger_is_lazy() -> None:
    """get_logger не вызывает setup_logger до первого обращения."""
    mock_logger = MagicMock()

    with patch("chutils.logger.core.setup_logger", return_value=mock_logger) as mock_setup:
        proxy = get_logger("lazy_test")

        assert isinstance(proxy, LazyLogger)
        assert proxy.name == "lazy_test"
        assert repr(proxy) == "<LazyLogger name='lazy_test' state=lazy>"
        mock_setup.assert_not_called()

        proxy.info("hello %s", "world")

        mock_setup.assert_called_once_with("lazy_test")
        mock_logger.info.assert_called_once_with("hello %s", "world")
        assert repr(proxy) == "<LazyLogger name='lazy_test' state=initialized>"


def test_get_logger_forwards_kwargs() -> None:
    """Аргументы get_logger передаются в setup_logger."""
    mock_logger = MagicMock()

    with patch("chutils.logger.core.setup_logger", return_value=mock_logger) as mock_setup:
        proxy = get_logger(
            "lazy_kwargs_test",
            log_level="DEBUG",
            force_reconfigure=True,
        )
        proxy.debug("msg")

    mock_setup.assert_called_once_with(
        "lazy_kwargs_test",
        log_level="DEBUG",
        force_reconfigure=True,
    )
    mock_logger.debug.assert_called_once_with("msg")


def test_get_logger_default_name() -> None:
    """Без аргументов используется имя app_logger."""
    mock_logger = MagicMock()

    with patch("chutils.logger.core.setup_logger", return_value=mock_logger) as mock_setup:
        proxy = get_logger()
        proxy.info("msg")

    mock_setup.assert_called_once_with("app_logger")
    mock_logger.info.assert_called_once_with("msg")


def test_lazy_logger_delegates_attribute_access() -> None:
    """Чтение и запись публичных атрибутов делегируются реальному логгеру."""
    dummy = _DummyLogger()

    with patch("chutils.logger.core.setup_logger", return_value=dummy) as mock_setup:
        proxy = get_logger("dummy")
        mock_setup.assert_not_called()

        proxy.warning("warn %s", "arg")
        assert dummy.calls == [(("warn %s", "arg"), {})]

        proxy.propagate = True
        assert dummy.propagate is True


def test_lazy_logger_dunder_does_not_initialize() -> None:
    """Обращение к отсутствующему dunder-атрибуту не запускает инициализацию."""
    with patch("chutils.logger.core.setup_logger") as mock_setup:
        proxy = get_logger("dunder_test")

        with pytest.raises(AttributeError):
            _ = proxy.__nonexistent__

        mock_setup.assert_not_called()


def test_lazy_logger_thread_safe_single_initialization() -> None:
    """Параллельные обращения инициализируют логгер ровно один раз."""
    mock_logger = MagicMock()

    with patch("chutils.logger.core.setup_logger", return_value=mock_logger) as mock_setup:
        proxy = get_logger("threaded_test")
        threads_count = 8
        barrier = threading.Barrier(threads_count)

        def worker(index: int) -> None:
            barrier.wait()
            proxy.info("message %d", index)

        threads = [
            threading.Thread(target=worker, args=(i,)) for i in range(threads_count)
        ]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()

    assert mock_setup.call_count == 1
    assert mock_logger.info.call_count == threads_count


def test_get_logger_resolves_to_chutils_logger() -> None:
    """После первого обращения прокси возвращает настоящий ChutilsLogger."""
    proxy = get_logger("lazy_real_test", force_reconfigure=True)

    resolved = proxy._resolve()

    assert isinstance(resolved, ChutilsLogger)
    assert proxy._logger is resolved


def test_lazy_logger_reentrant_call_during_setup_does_not_recurse() -> None:
    """Логирование во время setup_logger не приводит к RecursionError."""
    mock_logger = MagicMock()

    def fake_setup(name: str, **kwargs: Any) -> MagicMock:
        # Имитируем config/*, которые пишут в лог при чтении конфигурации.
        proxy.info("сообщение во время инициализации")
        return mock_logger

    with patch("chutils.logger.core.setup_logger", side_effect=fake_setup) as mock_setup:
        proxy = get_logger("reentrant_test")
        proxy.info("основное сообщение")

    mock_setup.assert_called_once_with("reentrant_test")
    mock_logger.info.assert_called_once_with("основное сообщение")
    assert proxy._logger is mock_logger


def test_lazy_logger_reentrant_call_exposes_chutils_methods() -> None:
    """Во время setup_logger доступны методы chutils-логгера (devdebug).

    Реентерабельный fallback использует logging.getLogger(), но chutils
    регистрирует ChutilsLogger через logging.setLoggerClass, поэтому метод
    devdebug доступен и без завершённой настройки.
    """
    mock_logger = MagicMock()
    errors: list[Exception] = []
    proxy = get_logger("reentrant_devdebug_test")

    def fake_setup(name: str, **kwargs: Any) -> MagicMock:
        try:
            proxy.devdebug("сообщение уровня devdebug")
        except Exception as exc:
            errors.append(exc)
        return mock_logger

    with patch("chutils.logger.core.setup_logger", side_effect=fake_setup):
        proxy.info("основное сообщение")

    assert errors == []
    assert mock_logger.info.call_count == 1
