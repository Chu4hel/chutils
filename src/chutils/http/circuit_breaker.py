"""
Потокобезопасное состояние Circuit Breaker для HTTP-политики отказоустойчивости.
"""

from __future__ import annotations

import threading
import time
from dataclasses import dataclass, field

from chutils.logger import get_logger

logger = get_logger(__name__)


@dataclass
class CircuitBreakerState:
    """Потокобезопасное состояние Circuit Breaker.

    Attributes:
        failure_threshold: Количество отказов для размыкания цепи.
        recovery_timeout: Время в секундах до попытки восстановления.
    """

    failure_threshold: int
    recovery_timeout: float

    _failure_count: int = field(default=0, init=False, repr=False)
    _opened_at: float | None = field(default=None, init=False, repr=False)
    _lock: threading.Lock = field(
        default_factory=threading.Lock, init=False, repr=False
    )

    @property
    def is_open(self) -> bool:
        """Возвращает True, если цепь разомкнута (запросы блокируются).

        Returns:
            True, если Circuit Breaker открыт и время восстановления не истекло.
        """
        with self._lock:
            if self._opened_at is None:
                return False
            if time.monotonic() - self._opened_at >= self.recovery_timeout:
                # Время восстановления истекло — переходим в half-open
                self._opened_at = None
                self._failure_count = 0
                return False
            return True

    def record_failure(self) -> None:
        """Фиксирует отказ; размыкает цепь при достижении порога."""
        with self._lock:
            self._failure_count += 1
            if self._failure_count >= self.failure_threshold:
                self._opened_at = time.monotonic()
                logger.warning(
                    "Circuit Breaker открыт после %d отказов. "
                    "Восстановление через %.1f сек.",
                    self._failure_count,
                    self.recovery_timeout,
                )

    def record_success(self) -> None:
        """Фиксирует успех; сбрасывает счётчик ошибок."""
        with self._lock:
            self._failure_count = 0
            self._opened_at = None
