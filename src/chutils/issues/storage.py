"""Файловый репозиторий для хранения и выборки Issue в файловой системе."""

import json
from pathlib import Path
from typing import Any

from chutils import setup_logger
from chutils.fs import atomic_write, ensure_dir
from chutils.issues.interfaces import IIssueRepository
from chutils.issues.models import Issue, IssueStatus

logger = setup_logger("chutils.issues.storage")

__all__ = ["FileIssueRepository"]


class FileIssueRepository(IIssueRepository):
    """Репозиторий для хранения задач и баг-репортов в файловой системе."""

    def __init__(self, base_dir: Path | str = ".issues") -> None:
        """Инициализирует файловый репозиторий Issue.

        Args:
            base_dir: Базовая директория для хранения карточек задач.
        """
        self.base_dir = Path(base_dir)
        self.screenshots_dir = self.base_dir / "screenshots"
        self.chats_dir = self.base_dir / "chats"
        ensure_dir(self.base_dir)
        ensure_dir(self.screenshots_dir)

    async def save(self, issue: Issue) -> None:
        """Сохраняет карточку Issue в виде JSON и Markdown файлов.

        Args:
            issue: Объект Issue для сохранения.
        """
        ensure_dir(self.base_dir)

        # 1. Сохранение метаданных в JSON
        json_path = self.base_dir / f"{issue.id}.json"
        json_content = json.dumps(
            issue.model_dump(mode="json"), indent=2, ensure_ascii=False
        )
        atomic_write(json_path, json_content)

        # 2. Сохранение человекочитаемого Markdown отчета
        md_path = self.base_dir / f"{issue.id}.md"
        md_content = self._render_markdown(issue)
        atomic_write(md_path, md_content)

    async def get_by_id(self, issue_id: str) -> Issue | None:
        """Загружает Issue по его идентификатору.

        Args:
            issue_id: Идентификатор задачи.

        Returns:
            Объект Issue или None, если файл не существует.
        """
        json_path = self.base_dir / f"{issue_id}.json"
        if not json_path.exists():
            return None

        try:
            raw_text = json_path.read_text(encoding="utf-8")
            data = json.loads(raw_text)
            return Issue.model_validate(data)
        except Exception:
            return None

    async def list_all(self, status: IssueStatus | None = None) -> list[Issue]:
        """Возвращает список всех Issue с опциональной фильтрацией по статусу.

        Args:
            status: Опциональный статус для фильтрации.

        Returns:
            Список объектов Issue, отсортированных по убыванию даты создания.
        """
        issues: list[Issue] = []
        if not self.base_dir.exists():
            return issues

        for file_path in self.base_dir.glob("*.json"):
            try:
                raw_text = file_path.read_text(encoding="utf-8")
                data = json.loads(raw_text)
                issue = Issue.model_validate(data)
                if status is None or issue.status == status:
                    issues.append(issue)
            except Exception as err:
                logger.debug(f"Не удалось распарсить файл {file_path}: {err}")
                continue

        issues.sort(key=lambda x: x.created_at, reverse=True)
        return issues

    async def delete(self, issue_id: str) -> bool:
        """Удаляет JSON, Markdown и связанный скриншот Issue.

        Args:
            issue_id: Идентификатор задачи.

        Returns:
            True, если хотя бы один файл был удален, иначе False.
        """
        deleted = False
        json_path = self.base_dir / f"{issue_id}.json"
        md_path = self.base_dir / f"{issue_id}.md"

        if json_path.exists():
            json_path.unlink()
            deleted = True

        if md_path.exists():
            md_path.unlink()
            deleted = True

        screenshot_path = self.screenshots_dir / f"{issue_id}.png"
        if screenshot_path.exists():
            screenshot_path.unlink()
            deleted = True

        self.clear_issue_chat_history(issue_id)

        return deleted

    async def save_screenshot(self, issue_id: str, screenshot_bytes: bytes) -> str:
        """Сохраняет бинарный скриншот ошибки.

        Args:
            issue_id: Идентификатор задачи.
            screenshot_bytes: Байты PNG-изображения.

        Returns:
            Относительный путь к сохраненному скриншоту.
        """
        ensure_dir(self.screenshots_dir)
        target_path = self.screenshots_dir / f"{issue_id}.png"
        atomic_write(target_path, screenshot_bytes, mode="wb")
        return f".issues/screenshots/{issue_id}.png"

    def _render_markdown(self, issue: Issue) -> str:
        """Формирует удобочитаемый Markdown документ для карточки Issue.

        Args:
            issue: Объект задачи.

        Returns:
            Строка с разметкой Markdown.
        """
        lines = [
            f"# [{issue.id}] {issue.title}",
            "",
            f"- **Тип**: `{issue.type.value}`",
            f"- **Критичность**: `{issue.severity.value}`",
            f"- **Статус**: `{issue.status.value}`",
            f"- **Источник**: `{issue.source.value}`",
            f"- **Дата создания**: `{issue.created_at.strftime('%Y-%m-%d %H:%M:%S')}`",
        ]

        if issue.rejection_reason:
            lines.extend(
                ["", f"> [!WARNING] Причина отклонения: {issue.rejection_reason}"]
            )

        lines.extend(["", "## Описание", "", issue.description])

        if issue.reproduction_steps:
            lines.extend(["", "## Шаги воспроизведения", "", issue.reproduction_steps])

        if issue.screenshot_path:
            lines.extend(
                [
                    "",
                    "## Снимок экрана сбоя",
                    "",
                    f"![Скриншот ошибки]({issue.screenshot_path})",
                ]
            )

        if issue.stack_trace:
            lines.extend(
                [
                    "",
                    "## Стэктрейс исключения",
                    "",
                    "```python",
                    issue.stack_trace,
                    "```",
                ]
            )

        if issue.proposed_solution:
            lines.extend(
                ["", "## Предлагаемый план решения", "", issue.proposed_solution]
            )

        if issue.impacted_files:
            lines.extend(["", "## Затронутые файлы проекта", ""])
            for path_str in issue.impacted_files:
                lines.append(f"- `{path_str}`")

        lines.append("")
        return "\n".join(lines)

    def load_brainstorm_history(self) -> list[dict[str, Any]]:
        """Загружает историю диалога брейншторма из JSON-файла.

        Returns:
            Список сообщений диалога брейншторма.
        """
        history_file = self.base_dir / "brainstorm_history.json"
        if not history_file.exists():
            return []
        try:
            content = history_file.read_text(encoding="utf-8")
            data = json.loads(content)
            if isinstance(data, list):
                return data
            return []
        except Exception as exc:
            logger.warning(f"Не удалось загрузить историю брейншторма: {exc}")
            return []

    def save_brainstorm_history(self, history: list[dict[str, Any]]) -> None:
        """Сохраняет историю диалога брейншторма в JSON-файл.

        Args:
            history: Список сообщений диалога.
        """
        ensure_dir(self.base_dir)
        history_file = self.base_dir / "brainstorm_history.json"
        try:
            content = json.dumps(history, indent=2, ensure_ascii=False)
            atomic_write(history_file, content)
        except Exception as exc:
            logger.warning(f"Не удалось сохранить историю брейншторма: {exc}")

    def clear_brainstorm_history(self) -> None:
        """Очищает историю диалога брейншторма."""
        history_file = self.base_dir / "brainstorm_history.json"
        if history_file.exists():
            try:
                history_file.unlink()
            except Exception as exc:
                logger.warning(f"Не удалось удалить файл истории брейншторма: {exc}")

    def _issue_chat_path(self, issue_id: str) -> Path:
        """Возвращает путь к файлу истории чата конкретного Issue.

        Args:
            issue_id: Идентификатор задачи.

        Returns:
            Путь к JSON-файлу истории чата.
        """
        return self.chats_dir / f"{Path(issue_id).name}.json"

    def load_issue_chat_history(self, issue_id: str) -> list[dict[str, Any]]:
        """Загружает историю AI-чата конкретного Issue.

        Args:
            issue_id: Идентификатор задачи.

        Returns:
            Список сообщений диалога (пустой, если истории нет).
        """
        path = self._issue_chat_path(issue_id)
        if not path.exists():
            return []
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            return data if isinstance(data, list) else []
        except Exception as exc:
            logger.warning(f"Не удалось загрузить чат Issue {issue_id}: {exc}")
            return []

    def save_issue_chat_history(
        self, issue_id: str, history: list[dict[str, Any]]
    ) -> None:
        """Сохраняет историю AI-чата конкретного Issue.

        Args:
            issue_id: Идентификатор задачи.
            history: Список сообщений диалога.
        """
        ensure_dir(self.chats_dir)
        try:
            content = json.dumps(history, indent=2, ensure_ascii=False)
            atomic_write(self._issue_chat_path(issue_id), content)
        except Exception as exc:
            logger.warning(f"Не удалось сохранить чат Issue {issue_id}: {exc}")

    def clear_issue_chat_history(self, issue_id: str) -> None:
        """Удаляет историю AI-чата конкретного Issue.

        Args:
            issue_id: Идентификатор задачи.
        """
        path = self._issue_chat_path(issue_id)
        if path.exists():
            try:
                path.unlink()
            except Exception as exc:
                logger.warning(f"Не удалось удалить чат Issue {issue_id}: {exc}")
