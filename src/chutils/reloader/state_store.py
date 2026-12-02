"""Хранилище персистентного состояния маркера перезапуска приложения."""

import json
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from chutils import setup_logger
from chutils.fs import atomic_write, ensure_dir

logger = setup_logger("chutils.reloader.state_store")

__all__ = ["RestartStateStore"]


class RestartStateStore:
    """Управляет сохранением, чтением и очисткой маркера запланированного рестарта."""

    def __init__(self, state_file: Path | str = "data/restart_marker.json") -> None:
        """Инициализирует хранилище маркера рестарта.

        Args:
            state_file: Путь к файлу маркера состояния перезапуска.
        """
        self.state_file = Path(state_file)

    def save_state(self, metadata: dict[str, Any] | None = None) -> None:
        """Сохраняет маркер запланированного перезапуска для восстановления активных задач.

        Args:
            metadata: Опциональный контекст перезапуска (причина, ID активных задач).
        """
        try:
            ensure_dir(self.state_file.parent)
            payload = {
                "timestamp": datetime.now(UTC).isoformat(),
                "metadata": metadata or {},
            }
            atomic_write(
                self.state_file,
                json.dumps(payload, indent=2, ensure_ascii=False),
            )
            logger.info(f"Маркер состояния рестарта сохранен в {self.state_file}")
        except Exception as e:
            logger.warning(
                f"Не удалось сохранить маркер рестарта в {self.state_file}: {e}"
            )

    def get_state(self) -> dict[str, Any] | None:
        """Считывает сохраненный маркер состояния предыдущего перезапуска.

        Returns:
            Словарь состояния или None, если маркер отсутствует или поврежден.
        """
        if not self.state_file.exists():
            return None
        try:
            data = json.loads(self.state_file.read_text(encoding="utf-8"))
            return data if isinstance(data, dict) else None
        except Exception as e:
            logger.warning(f"Ошибка чтения маркера рестарта {self.state_file}: {e}")
            return None

    def clear_state(self) -> None:
        """Удаляет маркер состояния рестарта после завершения восстановления."""
        if self.state_file.exists():
            try:
                self.state_file.unlink(missing_ok=True)
                logger.debug(f"Маркер рестарта {self.state_file} очищен.")
            except Exception as e:
                logger.warning(f"Не удалось удалить маркер {self.state_file}: {e}")
