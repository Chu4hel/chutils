"""Сервис автоматической фиксации и первичной диагностики сбоев времени выполнения (chutils.issues)."""

import json
import traceback
import uuid
from collections.abc import Callable
from datetime import UTC, datetime
from typing import Any

from chutils import setup_logger
from chutils.issues.interfaces import IIssueRepository
from chutils.issues.models import (
    Issue,
    IssueSeverity,
    IssueSource,
    IssueStatus,
    IssueType,
)

logger = setup_logger("chutils.issues.capturer")

__all__ = ["RuntimeErrorCapturer"]

ErrorClassifier = Callable[[Exception, str], tuple[str, IssueSeverity, list[str], str]]


class RuntimeErrorCapturer:
    """Сервис перехвата и диагностики необработанных сбоев приложения."""

    def __init__(
        self,
        repository: IIssueRepository,
        id_generator: Callable[[], str] | None = None,
        error_classifier: ErrorClassifier | None = None,
    ) -> None:
        """Инициализирует сервис фиксации сбоев.

        Args:
            repository: Репозиторий задач для сохранения карточек ошибок и скриншотов.
            id_generator: Опциональный генератор идентификаторов задач.
            error_classifier: Опциональный классификатор исключений (exc, context) -> (title, severity, impacted_files, proposed_solution).
        """
        self.repository = repository
        self._id_generator = id_generator or self._default_id_generator
        self._error_classifier = error_classifier

    @staticmethod
    def _default_id_generator() -> str:
        """Генерирует читаемый идентификатор задачи по умолчанию.

        Returns:
            Строка формата 'ISSUE-YYYYMMDD-XXXX'.
        """
        date_str = datetime.now(UTC).strftime("%Y%m%d")
        suffix = uuid.uuid4().hex[:4].upper()
        return f"ISSUE-{date_str}-{suffix}"

    async def capture_runtime_exception(
        self,
        exc: Exception,
        context_name: str,
        screenshot_bytes: bytes | None = None,
        additional_info: dict[str, Any] | None = None,
    ) -> Issue:
        """Автоматически создает баг-репорт при перехвате сбоя.

        Args:
            exc: Перехваченное исключение.
            context_name: Имя подсистемы (например, 'network' или 'ui').
            screenshot_bytes: Байты снимка экрана на момент сбоя.
            additional_info: Дополнительные контекстные параметры.

        Returns:
            Созданный экземпляр Issue в статусе PENDING_APPROVAL.
        """
        tb_lines = traceback.format_exception(type(exc), exc, exc.__traceback__)
        stack_trace = "".join(tb_lines)

        exc_type_name = type(exc).__name__

        # Пользовательский или стандартный классификатор
        if self._error_classifier is not None:
            title, severity, impacted_files, proposed_solution = self._error_classifier(
                exc, context_name
            )
        else:
            title = f"Сбой в подсистеме {context_name}: {exc_type_name}"
            severity = IssueSeverity.HIGH
            impacted_files = []
            proposed_solution = (
                "1. Изучить стэктрейс ошибки.\n"
                "2. Проверить доступность внешних ресурсов и корректность параметров.\n"
                "3. Добавить обработку пограничных условий и ретраи."
            )

        # Оверрайд из additional_info, если передан явно
        if additional_info:
            if "title" in additional_info:
                title = str(additional_info["title"])
            if "severity" in additional_info and isinstance(
                additional_info["severity"], IssueSeverity
            ):
                severity = additional_info["severity"]
            if "impacted_files" in additional_info and isinstance(
                additional_info["impacted_files"], list
            ):
                impacted_files = additional_info["impacted_files"]
            if "proposed_solution" in additional_info:
                proposed_solution = str(additional_info["proposed_solution"])

        save_screenshot_fn = getattr(self.repository, "save_screenshot", None)

        # Проверка существующих незавершенных задач для предотвращения дубликатов
        try:
            existing_issues = await self.repository.list_all()
            for existing in existing_issues:
                if existing.title == title and existing.status not in (
                    IssueStatus.RESOLVED,
                    IssueStatus.REJECTED,
                ):
                    count = existing.metadata.get("occurrences", 1) + 1
                    existing.metadata["occurrences"] = count
                    existing.metadata["last_seen"] = datetime.now(UTC).isoformat()
                    existing.stack_trace = stack_trace
                    existing.updated_at = datetime.now(UTC)
                    if screenshot_bytes and callable(save_screenshot_fn):
                        try:
                            s_path = await save_screenshot_fn(
                                existing.id, screenshot_bytes
                            )
                            if isinstance(s_path, str) and s_path:
                                existing.screenshot_path = s_path
                        except Exception as err:
                            logger.warning(
                                f"Не удалось обновить скриншот для {existing.id}: {err}"
                            )
                    if additional_info:
                        existing.metadata.update(additional_info)
                        existing.metadata["occurrences"] = count
                    await self.repository.save(existing)
                    logger.info(
                        f"Повторный сбой '{title}' зафиксирован в существующем баг-репорте {existing.id} "
                        f"(всего повторений: {count})"
                    )
                    return existing
        except Exception as err:
            logger.warning(
                f"Ошибка при проверке существующих баг-репортов на дубликаты: {err}"
            )

        issue_id = self._id_generator()
        screenshot_path: str | None = None
        if screenshot_bytes and callable(save_screenshot_fn):
            try:
                s_path = await save_screenshot_fn(issue_id, screenshot_bytes)
                if isinstance(s_path, str):
                    screenshot_path = s_path
            except Exception as err:
                logger.warning(f"Не удалось сохранить скриншот для {issue_id}: {err}")

        description = (
            f"В процессе работы модуля '{context_name}' возникло исключение: {exc}\n"
            f"Контекст: {json.dumps(additional_info or {}, default=str, ensure_ascii=False)}"
        )

        meta: dict[str, Any] = {
            "exception_type": exc_type_name,
            "exception_message": str(exc),
            "context": context_name,
            "occurrences": 1,
        }
        if additional_info:
            meta.update(additional_info)
            if "occurrences" not in meta:
                meta["occurrences"] = 1

        issue = Issue(
            id=issue_id,
            title=title,
            type=IssueType.BUG,
            severity=severity,
            status=IssueStatus.PENDING_APPROVAL,
            source=IssueSource.RUNTIME_ERROR,
            description=description,
            reproduction_steps=f"1. Выполнить операцию в модуле {context_name}.\n2. Наблюдается исключение {exc_type_name}.",
            stack_trace=stack_trace,
            screenshot_path=screenshot_path,
            impacted_files=impacted_files,
            proposed_solution=proposed_solution,
            metadata=meta,
        )

        await self.repository.save(issue)
        logger.info(f"Сформирован автоматический баг-репорт {issue_id}: {title}")
        return issue
