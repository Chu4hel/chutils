"""Пакет chutils.issues.

Автономная подсистема локального баг-трекинга, сбора ошибок времени выполнения
(Runtime Error Capturing) и HITL-модерации задач.
"""

from chutils.issues.capturer import RuntimeErrorCapturer
from chutils.issues.chat import (
    IssueChatService,
    build_issue_context,
    extract_json_object,
)
from chutils.issues.interfaces import (
    IIssueCollector,
    IIssueRepository,
)
from chutils.issues.lifecycle import IssueLifecycleService
from chutils.issues.models import (
    Issue,
    IssueSeverity,
    IssueSource,
    IssueStatus,
    IssueType,
    IssueUpdateProposal,
)
from chutils.issues.storage import FileIssueRepository

__all__ = [
    "FileIssueRepository",
    "IIssueCollector",
    "IIssueRepository",
    "Issue",
    "IssueChatService",
    "IssueLifecycleService",
    "IssueSeverity",
    "IssueSource",
    "IssueStatus",
    "IssueType",
    "IssueUpdateProposal",
    "RuntimeErrorCapturer",
    "build_issue_context",
    "extract_json_object",
]
