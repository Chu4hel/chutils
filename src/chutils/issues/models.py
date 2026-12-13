"""Модели данных для подсистемы управления задачами и баг-репортами (chutils.issues)."""

from datetime import datetime
from typing import Any

from pydantic import BaseModel, Field

from chutils.issues.enums import (
    IssueSeverity,
    IssueSource,
    IssueStatus,
    IssueType,
)

__all__ = [
    "Issue",
    "IssueSeverity",
    "IssueSource",
    "IssueStatus",
    "IssueType",
    "IssueUpdateProposal",
]


class Issue(BaseModel):
    """Сущность внутренней задачи или проблемы программного комплекса."""

    id: str = Field(
        ..., description="Уникальный идентификатор, например ISSUE-20261031-001"
    )
    title: str = Field(..., description="Краткий заголовок проблемы или предложения")
    type: IssueType = Field(default=IssueType.BUG, description="Тип задачи")
    severity: IssueSeverity = Field(
        default=IssueSeverity.MEDIUM, description="Критичность"
    )
    status: IssueStatus = Field(
        default=IssueStatus.PENDING_APPROVAL, description="Статус модерации"
    )
    source: IssueSource = Field(
        default=IssueSource.RUNTIME_ERROR, description="Источник происхождения"
    )

    description: str = Field(
        ..., description="Подробное описание проблемы или требования"
    )
    reproduction_steps: str | None = Field(
        default=None, description="Шаги воспроизведения сбоя"
    )
    stack_trace: str | None = Field(
        default=None, description="Трейсбек ошибки при runtime-сбое"
    )
    screenshot_path: str | None = Field(
        default=None,
        description="Относительный путь к скриншоту (.issues/screenshots/...)",
    )

    impacted_files: list[str] = Field(
        default_factory=list, description="Предполагаемые затронутые файлы проекта"
    )
    proposed_solution: str | None = Field(
        default=None, description="Архитектурный план решения или патча"
    )
    rejection_reason: str | None = Field(
        default=None, description="Причина отклонения пользователем"
    )

    created_at: datetime = Field(
        default_factory=datetime.now, description="Время создания"
    )
    updated_at: datetime = Field(
        default_factory=datetime.now, description="Время обновления"
    )
    metadata: dict[str, Any] = Field(
        default_factory=dict, description="Дополнительные метаданные"
    )


class IssueUpdateProposal(BaseModel):
    """Предложенные AI правки существующего Issue (применяются только после подтверждения)."""

    title: str | None = Field(default=None, description="Новый заголовок")
    description: str | None = Field(default=None, description="Новое описание")
    proposed_solution: str | None = Field(
        default=None, description="Новый план решения"
    )
    impacted_files: list[str] | None = Field(
        default=None, description="Новый список затронутых файлов"
    )
    type: IssueType | None = Field(default=None, description="Новый тип задачи")
    severity: IssueSeverity | None = Field(
        default=None, description="Новая критичность"
    )
    rationale: str = Field(default="", description="Краткое обоснование правок")
