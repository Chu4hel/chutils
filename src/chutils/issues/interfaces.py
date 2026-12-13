"""Интерфейсы хранилища и сборщика задач и баг-репортов (chutils.issues)."""

from abc import ABC, abstractmethod
from typing import Any

from chutils.issues.models import (
    Issue,
    IssueSeverity,
    IssueStatus,
    IssueType,
)

__all__ = [
    "IIssueCollector",
    "IIssueRepository",
]


class IIssueRepository(ABC):
    """Интерфейс репозитория для хранения и выборки Issue."""

    @abstractmethod
    async def save(self, issue: Issue) -> None:
        """Сохраняет или обновляет Issue в хранилище.

        Args:
            issue: Экземпляр сущности Issue.
        """

    @abstractmethod
    async def get_by_id(self, issue_id: str) -> Issue | None:
        """Возвращает Issue по уникальному идентификатору.

        Args:
            issue_id: Идентификатор задачи.

        Returns:
            Экземпляр Issue или None, если задача не найдена.
        """

    @abstractmethod
    async def list_all(self, status: IssueStatus | None = None) -> list[Issue]:
        """Возвращает список всех Issue с опциональной фильтрацией по статусу.

        Args:
            status: Опциональный фильтр по статусу.

        Returns:
            Список найденных объектов Issue.
        """

    @abstractmethod
    async def delete(self, issue_id: str) -> bool:
        """Удаляет Issue из хранилища.

        Args:
            issue_id: Идентификатор задачи.

        Returns:
            True, если задача успешно удалена, иначе False.
        """

    @abstractmethod
    def load_brainstorm_history(self) -> list[dict[str, Any]]:
        """Загружает сохраненную историю диалога брейншторма.

        Returns:
            Список сообщений диалога брейншторма.
        """

    @abstractmethod
    def save_brainstorm_history(self, history: list[dict[str, Any]]) -> None:
        """Сохраняет историю диалога брейншторма.

        Args:
            history: Список сообщений диалога.
        """

    @abstractmethod
    def clear_brainstorm_history(self) -> None:
        """Очищает историю диалога брейншторма."""

    @abstractmethod
    def load_issue_chat_history(self, issue_id: str) -> list[dict[str, Any]]:
        """Загружает историю AI-чата конкретного Issue.

        Args:
            issue_id: Идентификатор задачи.

        Returns:
            Список сообщений диалога.
        """

    @abstractmethod
    def save_issue_chat_history(
        self, issue_id: str, history: list[dict[str, Any]]
    ) -> None:
        """Сохраняет историю AI-чата конкретного Issue.

        Args:
            issue_id: Идентификатор задачи.
            history: Список сообщений диалога.
        """

    @abstractmethod
    def clear_issue_chat_history(self, issue_id: str) -> None:
        """Удаляет историю AI-чата конкретного Issue.

        Args:
            issue_id: Идентификатор задачи.
        """


class IIssueCollector(ABC):
    """Интерфейс сборщика и перехватчика сбоев для генерации баг-репортов."""

    @abstractmethod
    async def capture_runtime_exception(
        self,
        exc: Exception,
        context_name: str,
        screenshot_bytes: bytes | None = None,
        additional_info: dict[str, Any] | None = None,
    ) -> Issue:
        """Перехватывает исключение и создает черновик баг-репорта.

        Args:
            exc: Перехваченное исключение.
            context_name: Имя контекста или подсистемы.
            screenshot_bytes: Опциональный снимок экрана в байтах.
            additional_info: Дополнительные контекстные данные.

        Returns:
            Созданный экземпляр Issue.
        """

    @abstractmethod
    async def create_manual_issue(
        self,
        title: str,
        description: str,
        issue_type: IssueType = IssueType.FEATURE,
        severity: IssueSeverity = IssueSeverity.MEDIUM,
        impacted_files: list[str] | None = None,
        proposed_solution: str | None = None,
    ) -> Issue:
        """Создает карточку задачи вручную.

        Args:
            title: Заголовок задачи.
            description: Подробное описание.
            issue_type: Тип задачи.
            severity: Приоритет.
            impacted_files: Затронутые файлы проекта.
            proposed_solution: План решения.

        Returns:
            Созданный экземпляр Issue.
        """
