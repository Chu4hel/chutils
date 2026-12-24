import threading
from typing import Any

from chutils.env import is_package_installed, require_dependency

from .base import MetricsProvider

PROMETHEUS_AVAILABLE = is_package_installed("prometheus_client")
"Глобальный флаг доступности prometheus_client"

_PROMETHEUS_METRIC_TYPES: dict[str, str] = {
    "counter": "Counter",
    "gauge": "Gauge",
    "histogram": "Histogram",
}
"""Соответствие типов метрик chutils классам prometheus_client."""


class PrometheusMetricsProvider(MetricsProvider):
    """
    Провайдер метрик, транслирующий вызовы в prometheus_client.

    Использует ленивый импорт. Если библиотека prometheus_client отсутствует,
    выбрасывает OptionalDependencyError при инициализации.
    """

    def __init__(self) -> None:
        """Инициализирует PrometheusMetricsProvider."""
        require_dependency(
            "prometheus_client",
            available=PROMETHEUS_AVAILABLE,
            message="Библиотека 'prometheus_client' не установлена.",
            hint="Установите ее с помощью 'pip install chutils[metrics]' или 'pip install prometheus-client'.",
        )

        self._lock = threading.Lock()
        # Кэш созданных объектов метрик: { (name, label_names): prometheus_metric_object }
        self._metrics: dict[tuple[str, tuple[str, ...]], Any] = {}

    def _get_or_create_metric(
        self, name: str, metric_type: str, labels: dict[str, str] | None
    ) -> Any:
        label_names = sorted(labels.keys()) if labels else []
        cache_key = (name, tuple(label_names))

        with self._lock:
            if cache_key in self._metrics:
                return self._metrics[cache_key]

            # Создаем метрику через реестр классов prometheus_client
            import prometheus_client

            metric_class_name = _PROMETHEUS_METRIC_TYPES.get(metric_type)
            if metric_class_name is None:
                raise ValueError(f"Неизвестный тип метрики: {metric_type}")
            metric_class = getattr(prometheus_client, metric_class_name)
            metric: Any = metric_class(
                name, f"{metric_class_name} for {name}", labelnames=label_names
            )

            self._metrics[cache_key] = metric
            return metric

    def increment(
        self, name: str, value: float = 1.0, labels: dict[str, str] | None = None
    ) -> None:
        """Увеличить счетчик (Counter) на заданное значение.

        Args:
            name: Имя метрики.
            value: Добавляемое значение.
            labels: Словарь меток.
        """
        metric = self._get_or_create_metric(name, "counter", labels)
        if labels:
            metric.labels(**labels).inc(value)
        else:
            metric.inc(value)

    def set_gauge(
        self, name: str, value: float, labels: dict[str, str] | None = None
    ) -> None:
        """Установить значение датчика (Gauge).

        Args:
            name: Имя датчика.
            value: Устанавливаемое значение.
            labels: Словарь меток.
        """
        metric = self._get_or_create_metric(name, "gauge", labels)
        if labels:
            metric.labels(**labels).set(value)
        else:
            metric.set(value)

    def observe(
        self, name: str, value: float, labels: dict[str, str] | None = None
    ) -> None:
        """Записать значение в гистограмму/таймер (Histogram/Timer).

        Args:
            name: Имя метрики.
            value: Записываемое значение.
            labels: Словарь меток.
        """
        metric = self._get_or_create_metric(name, "histogram", labels)
        if labels:
            metric.labels(**labels).observe(value)
        else:
            metric.observe(value)

    def generate_latest(self) -> str:
        """Экспортировать накопленные метрики в текстовом формате.

        Returns:
            Строка с отформатированными метриками.
        """
        import prometheus_client

        return prometheus_client.generate_latest().decode("utf-8")

    def clear(self) -> None:
        """Очистить кэш провайдера (но не глобальный REGISTRY Prometheus)."""
        with self._lock:
            self._metrics.clear()
