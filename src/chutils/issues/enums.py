"""Перечисления (Enums) для подсистемы управления задачами (chutils.issues)."""

from enum import Enum

__all__ = [
    "IssueSeverity",
    "IssueSource",
    "IssueStatus",
    "IssueType",
]


class IssueType(str, Enum):
    """Тип внутренней задачи или проблемы."""

    BUG = "bug"
    FEATURE = "feature"
    IMPROVEMENT = "improvement"
    REFACTOR = "refactor"


class IssueSeverity(str, Enum):
    """Уровень критичности проблемы."""

    CRITICAL = "critical"
    HIGH = "high"
    MEDIUM = "medium"
    LOW = "low"


class IssueStatus(str, Enum):
    """Жизненный цикл задачи (Human-in-the-Loop)."""

    PENDING_APPROVAL = "pending_approval"
    APPROVED = "approved"
    REJECTED = "rejected"
    IN_PROGRESS = "in_progress"
    RESOLVED = "resolved"


class IssueSource(str, Enum):
    """Источник происхождения Issue."""

    RUNTIME_ERROR = "runtime_error"
    LOG_AUDIT = "log_audit"
    USER_DIALOG = "user_dialog"
    MANUAL = "manual"
