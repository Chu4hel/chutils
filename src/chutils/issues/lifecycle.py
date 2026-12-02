"""Сервис управления жизненным циклом и HITL-модерацией задач (chutils.issues)."""

import uuid
from datetime import UTC, datetime

from chutils import setup_logger
from chutils.issues.interfaces import IIssueRepository
from chutils.issues.models import (
    Issue,
    IssueSeverity,
    IssueSource,
    IssueStatus,
    IssueType,
    IssueUpdateProposal,
)

logger = setup_logger("chutils.issues.lifecycle")

__all__ = ["IssueLifecycleService"]


class IssueLifecycleService:
    """Сервис жизненного цикла задач: создание, модерация статусов и бэклог."""

    def __init__(self, repository: IIssueRepository) -> None:
        """Инициализирует сервис жизненного цикла задач.

        Args:
            repository: Репозиторий задач.
        """
        self.repository = repository

    def generate_issue_id(self) -> str:
        """Генерирует читаемый идентификатор задачи.

        Returns:
            Строка формата 'ISSUE-YYYYMMDD-XXXX'.
        """
        date_str = datetime.now(UTC).strftime("%Y%m%d")
        suffix = uuid.uuid4().hex[:4].upper()
        return f"ISSUE-{date_str}-{suffix}"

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
        try:
            existing_issues = await self.repository.list_all()
            for existing in existing_issues:
                if existing.title == title and existing.status not in (
                    IssueStatus.RESOLVED,
                    IssueStatus.REJECTED,
                ):
                    logger.info(
                        f"Задача '{title}' уже существует в статусе {existing.status.value} "
                        f"({existing.id}). Обновляем существующую запись вместо создания дубликата."
                    )
                    existing.description = description
                    if impacted_files:
                        existing.impacted_files = impacted_files
                    if proposed_solution:
                        existing.proposed_solution = proposed_solution
                    existing.severity = severity
                    existing.updated_at = datetime.now(UTC)
                    await self.repository.save(existing)
                    return existing
        except Exception as err:
            logger.warning(
                f"Ошибка при проверке существующих задач на дубликаты: {err}"
            )

        issue_id = self.generate_issue_id()
        issue = Issue(
            id=issue_id,
            title=title,
            type=issue_type,
            severity=severity,
            status=IssueStatus.PENDING_APPROVAL,
            source=IssueSource.MANUAL,
            description=description,
            impacted_files=impacted_files or [],
            proposed_solution=proposed_solution,
        )
        await self.repository.save(issue)
        logger.info(f"Создана ручная задача {issue_id}: '{title}'")
        return issue

    async def approve_issue(self, issue_id: str) -> Issue | None:
        """Одобряет задачу и переводит ее в бэклог (APPROVED).

        Args:
            issue_id: Идентификатор задачи.

        Returns:
            Обновленный объект Issue или None, если задача не найдена.
        """
        issue = await self.repository.get_by_id(issue_id)
        if not issue:
            return None

        issue.status = IssueStatus.APPROVED
        issue.updated_at = datetime.now(UTC)
        await self.repository.save(issue)
        logger.info(f"Задача {issue_id} одобрена (APPROVED)")
        return issue

    async def reject_issue(self, issue_id: str, reason: str = "") -> Issue | None:
        """Отклоняет задачу с указанием причины (REJECTED).

        Args:
            issue_id: Идентификатор задачи.
            reason: Причина отклонения.

        Returns:
            Обновленный объект Issue или None, если задача не найдена.
        """
        issue = await self.repository.get_by_id(issue_id)
        if not issue:
            return None

        issue.status = IssueStatus.REJECTED
        issue.rejection_reason = reason
        issue.updated_at = datetime.now(UTC)
        await self.repository.save(issue)
        logger.info(f"Задача {issue_id} отклонена: {reason}")
        return issue

    async def resolve_issue(
        self, issue_id: str, resolution_notes: str = ""
    ) -> Issue | None:
        """Переводит задачу в статус успешно завершенной (RESOLVED).

        Args:
            issue_id: Идентификатор задачи.
            resolution_notes: Опциональные заметки о решении.

        Returns:
            Обновленный объект Issue или None, если задача не найдена.
        """
        issue = await self.repository.get_by_id(issue_id)
        if not issue:
            return None

        issue.status = IssueStatus.RESOLVED
        if resolution_notes:
            issue.proposed_solution = resolution_notes
        issue.updated_at = datetime.now(UTC)
        await self.repository.save(issue)
        logger.info(f"Задача {issue_id} помечена как выполненная (RESOLVED)")
        return issue

    async def reopen_issue(self, issue_id: str) -> Issue | None:
        """Возвращает задачу на повторное рассмотрение (PENDING_APPROVAL).

        Args:
            issue_id: Идентификатор задачи.

        Returns:
            Обновленный объект Issue или None, если задача не найдена.
        """
        issue = await self.repository.get_by_id(issue_id)
        if not issue:
            return None

        issue.status = IssueStatus.PENDING_APPROVAL
        issue.rejection_reason = None
        issue.updated_at = datetime.now(UTC)
        await self.repository.save(issue)
        logger.info(f"Задача {issue_id} переоткрыта (PENDING_APPROVAL)")
        return issue

    async def update_issue_status(
        self, issue_id: str, new_status: IssueStatus
    ) -> Issue | None:
        """Устанавливает произвольный статус задачи.

        Args:
            issue_id: Идентификатор задачи.
            new_status: Новый статус задачи.

        Returns:
            Обновленный экземпляр Issue или None при отсутствии задачи.
        """
        issue = await self.repository.get_by_id(issue_id)
        if not issue:
            return None

        issue.status = new_status
        if new_status == IssueStatus.PENDING_APPROVAL:
            issue.rejection_reason = None
        issue.updated_at = datetime.now(UTC)
        await self.repository.save(issue)
        logger.info(f"Статус задачи {issue_id} изменен на {new_status.value}")
        return issue

    async def apply_update_proposal(
        self, issue_id: str, proposal: IssueUpdateProposal
    ) -> Issue | None:
        """Применяет подтвержденные пользователем правки AI к Issue.

        Args:
            issue_id: Идентификатор задачи.
            proposal: Предложение правок.

        Returns:
            Обновленный экземпляр Issue или None при отсутствии задачи.
        """
        issue = await self.repository.get_by_id(issue_id)
        if not issue:
            return None

        if proposal.title is not None and proposal.title.strip():
            issue.title = proposal.title.strip()
        if proposal.description is not None and proposal.description.strip():
            issue.description = proposal.description.strip()
        if (
            proposal.proposed_solution is not None
            and proposal.proposed_solution.strip()
        ):
            issue.proposed_solution = proposal.proposed_solution.strip()
        if proposal.impacted_files is not None:
            issue.impacted_files = proposal.impacted_files
        if proposal.type is not None:
            issue.type = proposal.type
        if proposal.severity is not None:
            issue.severity = proposal.severity

        issue.updated_at = datetime.now(UTC)
        await self.repository.save(issue)
        logger.info(f"К задаче {issue_id} успешно применены предложенные правки.")
        return issue
