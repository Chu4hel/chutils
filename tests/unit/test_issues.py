"""Модульные тесты пакета chutils.issues."""

from pathlib import Path
from unittest.mock import AsyncMock

import pytest

from chutils.issues import (
    FileIssueRepository,
    Issue,
    IssueChatService,
    IssueLifecycleService,
    IssueSeverity,
    IssueSource,
    IssueStatus,
    IssueType,
    IssueUpdateProposal,
    RuntimeErrorCapturer,
    build_issue_context,
    extract_json_object,
)


def test_issues_models() -> None:
    """Проверяет модели данных пакета chutils.issues и ленивый экспорт."""
    import chutils

    assert chutils.Issue is Issue
    assert chutils.FileIssueRepository is FileIssueRepository

    issue = Issue(
        id="ISSUE-20261118-001",
        title="Тестовая ошибка",
        type=IssueType.BUG,
        severity=IssueSeverity.HIGH,
        status=IssueStatus.PENDING_APPROVAL,
        source=IssueSource.RUNTIME_ERROR,
        description="Подробности сбоя",
    )
    assert issue.id == "ISSUE-20261118-001"
    assert issue.type == IssueType.BUG
    assert issue.severity == IssueSeverity.HIGH
    assert issue.status == IssueStatus.PENDING_APPROVAL

    proposal = IssueUpdateProposal(
        title="Новый заголовок",
        rationale="Уточнение проблемы",
    )
    assert proposal.title == "Новый заголовок"
    assert proposal.rationale == "Уточнение проблемы"


@pytest.mark.asyncio
async def test_issues_file_repository(tmp_path: Path) -> None:
    """Проверяет операции сохранения и чтения в FileIssueRepository."""
    repo = FileIssueRepository(base_dir=tmp_path / "issues")

    issue = Issue(
        id="ISSUE-TEST-1",
        title="Проблема с сетью",
        description="Таймаут соединения",
    )

    await repo.save(issue)
    assert (tmp_path / "issues" / "ISSUE-TEST-1.json").exists()
    assert (tmp_path / "issues" / "ISSUE-TEST-1.md").exists()

    loaded = await repo.get_by_id("ISSUE-TEST-1")
    assert loaded is not None
    assert loaded.title == "Проблема с сетью"

    all_issues = await repo.list_all()
    assert len(all_issues) == 1
    assert all_issues[0].id == "ISSUE-TEST-1"

    path = await repo.save_screenshot("ISSUE-TEST-1", b"fake_png_data")
    assert "ISSUE-TEST-1.png" in path
    assert (tmp_path / "issues" / "screenshots" / "ISSUE-TEST-1.png").exists()

    assert repo.load_issue_chat_history("ISSUE-TEST-1") == []
    repo.save_issue_chat_history(
        "ISSUE-TEST-1", [{"role": "user", "content": "Привет"}]
    )
    chat_hist = repo.load_issue_chat_history("ISSUE-TEST-1")
    assert len(chat_hist) == 1
    assert chat_hist[0]["content"] == "Привет"

    assert repo.load_brainstorm_history() == []
    repo.save_brainstorm_history([{"msg": "idea"}])
    assert len(repo.load_brainstorm_history()) == 1
    repo.clear_brainstorm_history()
    assert repo.load_brainstorm_history() == []

    deleted = await repo.delete("ISSUE-TEST-1")
    assert deleted is True
    assert await repo.get_by_id("ISSUE-TEST-1") is None


@pytest.mark.asyncio
async def test_issues_lifecycle_service(tmp_path: Path) -> None:
    """Проверяет операции жизненного цикла в IssueLifecycleService."""
    repo = FileIssueRepository(base_dir=tmp_path / "issues")
    service = IssueLifecycleService(repository=repo)

    issue = await service.create_manual_issue(
        title="Добавить темную тему",
        description="Пользователи просят темную тему",
        issue_type=IssueType.FEATURE,
        severity=IssueSeverity.LOW,
    )
    assert issue.id.startswith("ISSUE-")
    assert issue.status == IssueStatus.PENDING_APPROVAL

    dup = await service.create_manual_issue(
        title="Добавить темную тему",
        description="Обновленное описание",
    )
    assert dup.id == issue.id
    assert dup.description == "Обновленное описание"

    approved = await service.approve_issue(issue.id)
    assert approved is not None
    assert approved.status == IssueStatus.APPROVED

    resolved = await service.resolve_issue(issue.id)
    assert resolved is not None
    assert resolved.status == IssueStatus.RESOLVED

    reopened = await service.reopen_issue(issue.id)
    assert reopened is not None
    assert reopened.status == IssueStatus.PENDING_APPROVAL

    rejected = await service.reject_issue(issue.id, reason="Не входит в MVP")
    assert rejected is not None
    assert rejected.status == IssueStatus.REJECTED
    assert rejected.rejection_reason == "Не входит в MVP"

    proposal = IssueUpdateProposal(
        title="Добавить поддержку тем оформления",
        severity=IssueSeverity.MEDIUM,
    )
    updated = await service.apply_update_proposal(issue.id, proposal)
    assert updated is not None
    assert updated.title == "Добавить поддержку тем оформления"
    assert updated.severity == IssueSeverity.MEDIUM


@pytest.mark.asyncio
async def test_issues_runtime_capturer(tmp_path: Path) -> None:
    """Проверяет перехват исключений в RuntimeErrorCapturer."""
    repo = FileIssueRepository(base_dir=tmp_path / "issues")
    capturer = RuntimeErrorCapturer(repository=repo)

    try:
        raise ConnectionResetError("Connection lost to server")
    except Exception as exc:
        issue = await capturer.capture_runtime_exception(
            exc=exc,
            context_name="network_worker",
            screenshot_bytes=b"fake_screen",
            additional_info={"endpoint": "https://api.example.com"},
        )

    assert issue.id.startswith("ISSUE-")
    assert "ConnectionResetError" in issue.title
    assert issue.source == IssueSource.RUNTIME_ERROR
    assert issue.status == IssueStatus.PENDING_APPROVAL
    assert issue.stack_trace is not None
    assert "Connection lost to server" in issue.stack_trace
    assert issue.metadata["context"] == "network_worker"
    assert issue.screenshot_path is not None


@pytest.mark.asyncio
async def test_issues_chat_service(tmp_path: Path) -> None:
    """Проверяет контекст, диалог и применение правок в IssueChatService."""
    repo = FileIssueRepository(base_dir=tmp_path / "issues")
    issue = Issue(
        id="ISSUE-CHAT-1",
        title="Ошибка авторизации",
        description="Неверный токен",
    )
    await repo.save(issue)

    ctx = build_issue_context(issue)
    assert "ISSUE-CHAT-1" in ctx
    assert "Ошибка авторизации" in ctx

    json_text = (
        'Ответ модели: ```json\n{"title": "Уточненный заголовок", "type": "bug"}\n```'
    )
    extracted = extract_json_object(json_text)
    assert extracted["title"] == "Уточненный заголовок"

    mock_chat_fn = AsyncMock(return_value="Предлагаю обновить заголовок.")
    mock_json_fn = AsyncMock(
        return_value='{"title": "Исправленный заголовок", "rationale": "Точнее отражает суть"}'
    )

    chat_service = IssueChatService(
        repository=repo,
        chat_fn=mock_chat_fn,
        json_fn=mock_json_fn,
    )

    proposal = await chat_service.propose_update("ISSUE-CHAT-1")
    assert proposal.title == "Исправленный заголовок"
    assert proposal.rationale == "Точнее отражает суть"

    applied = await chat_service.apply_update("ISSUE-CHAT-1", proposal)
    assert applied.title == "Исправленный заголовок"
    assert "ai_revisions" in applied.metadata
