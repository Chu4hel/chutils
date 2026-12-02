"""Сервис AI-обсуждения существующего Issue с предложением и применением правок (chutils.issues)."""

import asyncio
import json
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime
from typing import Any

from chutils import setup_logger
from chutils.issues.interfaces import IIssueRepository
from chutils.issues.models import Issue, IssueUpdateProposal

logger = setup_logger("chutils.issues.chat")

__all__ = [
    "IssueChatService",
    "build_issue_context",
    "extract_json_object",
]

ChatFn = Callable[[list[dict[str, str]], str], Awaitable[str]]
JsonFn = Callable[[str], Awaitable[str]]


def build_issue_context(issue: Issue) -> str:
    """Формирует текстовый контекст Issue для передачи в LLM.

    Args:
        issue: Обсуждаемая задача.

    Returns:
        Многострочное описание задачи.
    """
    parts = [
        f"ID: {issue.id}",
        f"Заголовок: {issue.title}",
        (
            f"Тип: {issue.type.value}; критичность: {issue.severity.value}; "
            f"статус: {issue.status.value}"
        ),
        f"Описание:\n{issue.description}",
    ]
    if issue.reproduction_steps:
        parts.append(f"Шаги воспроизведения:\n{issue.reproduction_steps}")
    if issue.stack_trace:
        parts.append(f"Стэктрейс:\n{issue.stack_trace[-2000:]}")
    if issue.proposed_solution:
        parts.append(f"Текущий план решения:\n{issue.proposed_solution}")
    if issue.impacted_files:
        parts.append("Затронутые файлы: " + ", ".join(issue.impacted_files))
    return "\n".join(parts)


def extract_json_object(raw: str) -> dict[str, Any]:
    """Извлекает первый JSON-объект из ответа LLM (с учётом ```-обёрток).

    Args:
        raw: Сырой текст ответа модели.

    Returns:
        Словарь, разобранный из JSON.

    Raises:
        ValueError: Если JSON-объект не найден или невалиден.
        TypeError: Если разобранный JSON не является объектом.
    """
    start = raw.find("{")
    end = raw.rfind("}")
    if start == -1 or end <= start:
        raise ValueError("JSON-объект не найден в ответе модели")
    data = json.loads(raw[start : end + 1])
    if not isinstance(data, dict):
        raise TypeError("Ответ модели не является JSON-объектом")
    return data


class IssueChatService:
    """Диалог с AI по конкретному Issue и безопасное применение правок."""

    def __init__(
        self,
        repository: IIssueRepository,
        chat_fn: ChatFn,
        json_fn: JsonFn,
    ) -> None:
        """Инициализирует сервис.

        Args:
            repository: Репозиторий Issue и историй чатов.
            chat_fn: Функция диалога (история, сообщение) -> ответ AI.
            json_fn: Функция получения сырого JSON-ответа от LLM по промпту.
        """
        self.repository = repository
        self._chat_fn = chat_fn
        self._json_fn = json_fn
        self._tasks: dict[str, asyncio.Task[None]] = {}
        self.cleanup_stale_pending()

    def cleanup_stale_pending(self) -> None:
        """Помечает зависшие pending-сообщения чатов Issue как прерванные."""
        chats_dir = getattr(self.repository, "chats_dir", None)
        if chats_dir is None or not chats_dir.exists():
            return
        for path in chats_dir.glob("*.json"):
            issue_id = path.stem
            history = self.repository.load_issue_chat_history(issue_id)
            modified = False
            for m in history:
                if m.get("role") == "assistant" and m.get("status") == "pending":
                    m["status"] = "interrupted"
                    m["content"] = (
                        "Генерация ответа была прервана перезапуском приложения."
                    )
                    modified = True
            if modified:
                self.repository.save_issue_chat_history(issue_id, history)

    def load_history(self, issue_id: str) -> list[dict[str, Any]]:
        """Загружает историю чата Issue.

        Args:
            issue_id: Идентификатор задачи.

        Returns:
            Список сообщений чата.
        """
        return self.repository.load_issue_chat_history(issue_id)

    def clear_history(self, issue_id: str) -> None:
        """Очищает историю чата Issue.

        Args:
            issue_id: Идентификатор задачи.
        """
        self.repository.clear_issue_chat_history(issue_id)

    def is_in_progress(self, issue_id: str) -> bool:
        """Проверяет, идёт ли фоновый запрос к AI по данному Issue.

        Args:
            issue_id: Идентификатор задачи.

        Returns:
            True, если фоновая генерация ответа ещё выполняется.
        """
        task = self._tasks.get(issue_id)
        return task is not None and not task.done()

    async def submit_message(self, issue_id: str, user_message: str) -> None:
        """Добавляет сообщение в чат Issue и запускает фоновую генерацию ответа.

        Args:
            issue_id: Идентификатор задачи.
            user_message: Сообщение пользователя.

        Raises:
            ValueError: Если Issue не найден.
        """
        issue = await self.repository.get_by_id(issue_id)
        if issue is None:
            raise ValueError(f"Issue {issue_id} не найден")

        history = self.load_history(issue_id)
        now = datetime.now(UTC).isoformat()
        history.append({"role": "user", "content": user_message, "timestamp": now})
        history.append(
            {
                "role": "assistant",
                "content": "",
                "status": "pending",
                "timestamp": now,
            }
        )
        self.repository.save_issue_chat_history(issue_id, history)
        self._tasks[issue_id] = asyncio.create_task(
            self._run(issue_id, issue, user_message)
        )

    async def _run(self, issue_id: str, issue: Issue, user_message: str) -> None:
        """Фоновый воркер: получает ответ AI и записывает его в историю.

        Args:
            issue_id: Идентификатор задачи.
            issue: Объект задачи.
            user_message: Сообщение пользователя.
        """
        status, content = "done", ""
        try:
            history = self.load_history(issue_id)
            history_for_llm = [
                {"role": m.get("role", "user"), "content": m.get("content", "")}
                for m in history[:-2]
                if m.get("content")
            ]
            prompt = (
                "Мы обсуждаем СУЩЕСТВУЮЩУЮ задачу проекта. Отвечай с учётом её контекста; "
                "помогай уточнять описание, план решения и затронутые файлы.\n\n"
                f"КОНТЕКСТ ЗАДАЧИ:\n{build_issue_context(issue)}\n\n"
                f"СООБЩЕНИЕ ПОЛЬЗОВАТЕЛЯ:\n{user_message}"
            )
            content = await self._chat_fn(history_for_llm, prompt)
        except Exception as exc:
            logger.warning(f"Ошибка чата Issue {issue_id}: {exc}")
            status, content = "error", f"Не удалось получить ответ: {exc}"

        updated = self.load_history(issue_id)
        for m in reversed(updated):
            if m.get("role") == "assistant" and m.get("status") == "pending":
                m.update(
                    content=content,
                    status=status,
                    timestamp=datetime.now(UTC).isoformat(),
                )
                break
        self.repository.save_issue_chat_history(issue_id, updated)

    async def propose_update(self, issue_id: str) -> IssueUpdateProposal:
        """Просит AI предложить правки Issue на основе обсуждения.

        Args:
            issue_id: Идентификатор задачи.

        Returns:
            Валидированное предложение правок (поля без изменений — None).

        Raises:
            ValueError: Если Issue не найден или ответ AI невалиден.
        """
        issue = await self.repository.get_by_id(issue_id)
        if issue is None:
            raise ValueError(f"Issue {issue_id} не найден")

        dialog = "\n".join(
            f"{m.get('role', 'user').upper()}: {m.get('content', '')}"
            for m in self.load_history(issue_id)
            if m.get("content") and m.get("status", "done") == "done"
        )
        prompt = (
            "На основе обсуждения предложи правки существующей задачи. Верни ТОЛЬКО "
            "валидный JSON с необязательными ключами: title, description, "
            "proposed_solution (пошаговый план), impacted_files (список путей), "
            "type ('bug'|'feature'|'improvement'|'refactor'), "
            "severity ('critical'|'high'|'medium'|'low'), rationale (кратко, что и "
            "почему изменено). Включай только те ключи, которые нужно изменить.\n\n"
            f"ТЕКУЩАЯ ЗАДАЧА:\n{build_issue_context(issue)}\n\nОБСУЖДЕНИЕ:\n{dialog}"
        )
        raw = await self._json_fn(prompt)
        try:
            return IssueUpdateProposal.model_validate(extract_json_object(raw))
        except Exception as exc:
            raise ValueError(f"Не удалось разобрать предложение AI: {exc}") from exc

    async def apply_update(self, issue_id: str, proposal: IssueUpdateProposal) -> Issue:
        """Применяет подтверждённые правки к Issue (статус не меняется).

        Args:
            issue_id: Идентификатор задачи.
            proposal: Подтверждённое предложение правок.

        Returns:
            Обновлённый Issue.

        Raises:
            ValueError: Если Issue не найден.
        """
        issue = await self.repository.get_by_id(issue_id)
        if issue is None:
            raise ValueError(f"Issue {issue_id} не найден")

        changes = proposal.model_dump(exclude={"rationale"}, exclude_none=True)
        for field, value in changes.items():
            setattr(issue, field, value)

        now = datetime.now(UTC)
        issue.updated_at = now
        revisions = issue.metadata.setdefault("ai_revisions", [])
        revisions.append(
            {
                "at": now.isoformat(),
                "fields": sorted(changes),
                "rationale": proposal.rationale,
            }
        )
        await self.repository.save(issue)
        logger.info(f"Issue {issue_id} обновлён через AI-чат: {sorted(changes)}")
        return issue
