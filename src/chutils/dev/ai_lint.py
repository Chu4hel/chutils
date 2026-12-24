"""
Ядро движка проверки AI-готовности (ai-lint).
Определяет базовые классы Rule, LintResult и LinterEngine.

## Инлайное подавление предупреждений

Чтобы подавить срабатывание специфического правила на отдельной строке или блоке, добавь
в конец строки (или в строку непосредственно перед ней) комментарий в формате::

    # chutils: ignore[<ИмяПравила>]

Примеры::

    import logging  # chutils: ignore[ChutilsIntegrationRule]
    os.mkdir(path, parents=True)  # chutils: ignore[ChutilsIntegrationRule]

    # chutils: ignore[ChutilsIntegrationRule]
    some_call_on_next_line()

Можно перечислить несколько правил через запятую::

    code()  # chutils: ignore[ChutilsIntegrationRule, SecurityHardcodeRule]

Чтобы подавить все правила сразу::

    code()  # chutils: ignore[all]

Правила, доступные по умолчанию::

    ManifestRule, DocstringQualityRule, SecurityHardcodeRule,
    ChutilsIntegrationRule, APIMapRule, EnvSyncRule,
    CodeDecompositionRule, APIMapHashRule, FileDependencySyncRule,
    UpgradeCheckRule, LinterCoverageRule, ExportConsistencyRule
"""

from __future__ import annotations

import fnmatch
import importlib.util
import os
import re
from pathlib import Path
from typing import Any

INLINE_IGNORE_SYNTAX: str = "# chutils: ignore[<RuleName>]"
"""Синтаксис инлайного подавления предупреждений ai-lint.

Добавьте комментарий в конец строки или строкой выше:

    import logging  # chutils: ignore[ChutilsIntegrationRule]
    code()  # chutils: ignore[RuleA, RuleB]
    code()  # chutils: ignore[all]
"""

IGNORE_PATTERN = re.compile(
    r"#\s*chutils:\s*ignore\s*\[\s*([^\]]+)\s*\]", re.IGNORECASE
)

try:
    from pydantic import BaseModel

    HAS_PYDANTIC = True
except ImportError:
    HAS_PYDANTIC = False

    class BaseModel:  # type: ignore[no-redef]
        """Временный базовый класс-заглушка при отсутствии Pydantic."""


if HAS_PYDANTIC:

    class LintResult(BaseModel):
        """
        Представляет результат одной проверки правила.
        """

        rule_name: str
        message: str
        severity: str
        file_path: str | None = None
        line_number: int | None = None
        fix_suggestion: str | None = None
else:

    class LintResult:  # type: ignore[no-redef]
        """
        Представляет результат одной проверки правила (Fallback версия без Pydantic).
        """

        def __init__(
            self,
            rule_name: str,
            message: str,
            severity: str,
            file_path: str | None = None,
            line_number: int | None = None,
            fix_suggestion: str | None = None,
        ) -> None:
            """Инициализирует fallback-результат проверки правила.

            Args:
                rule_name: Название правила.
                message: Сообщение об ошибке/предупреждении.
                severity: Критичность проблемы.
                file_path: Опциональный путь к файлу.
                line_number: Номер строки.
                fix_suggestion: Рекомендация по исправлению.
            """
            self.rule_name = rule_name
            self.message = message
            self.severity = severity
            self.file_path = file_path
            self.line_number = line_number
            self.fix_suggestion = fix_suggestion


class Rule:
    """
    Абстрактный базовый класс для всех правил линтера.

    Каждое правило должно переопределить метод ``check()`` и задать атрибуты ``name``,
    ``description`` и ``severity``.

    ## Подавление срабатываний инлайн (inline suppress)

    Любое срабатывание правила можно подавить без изменения правил, добавив комментарий
    в конец проблемной строки или в строку непосредственно перед ней::

        import logging  # chutils: ignore[ChutilsIntegrationRule]
        code()         # chutils: ignore[RuleA, RuleB]
        # chutils: ignore[ChutilsIntegrationRule]
        some_call()

    Для подавления всех правил сразу используйте ``all``::

        code()  # chutils: ignore[all]

    Правила не должны сами проверять инлайн-комментарии: фильтрация выполняется
    автоматически в ``LinterEngine.run()``.
    """

    name: str = ""
    description: str = ""
    severity: str = "error"  # Может быть "error" или "warn"
    staged: bool = False
    config: dict[str, Any]

    def __init__(self) -> None:
        self.config = {}

    def check(self, base_dir: str, files: list[str]) -> list[LintResult]:
        """
        Выполняет проверку правила по списку файлов.

        Args:
            base_dir: Путь к корню проверяемого проекта.
            files: Список абсолютных путей к файлам проекта.

        Returns:
            Список объектов LintResult с найденными проблемами.

        Note:
            Подавить срабатывания отдельного срабатывания можно инлайн-комментарием
            ``# chutils: ignore[<name>]`` — без изменения правила.
        """
        raise NotImplementedError("Каждое правило должно реализовывать метод check.")


def load_custom_rules(custom_rules_path: str) -> list[Rule]:
    """
    Динамически загружает пользовательские правила из указанного файла.

    Args:
        custom_rules_path: Путь к файлу с правилами (например, .chutils/lint_rules.py).

    Returns:
        Список загруженных экземпляров пользовательских правил.
    """
    rules: list[Rule] = []
    path = Path(custom_rules_path)
    if not path.exists():
        return rules

    try:
        spec = importlib.util.spec_from_file_location("custom_lint_rules", str(path))
        if spec and spec.loader:
            module = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(module)
            # Находим все классы в модуле, которые наследуют Rule
            for attr_name in dir(module):
                attr = getattr(module, attr_name)
                if (
                    isinstance(attr, type)
                    and issubclass(attr, Rule)
                    and attr is not Rule
                ):
                    rules.append(attr())
    except Exception:
        # В случае ошибок загрузки возвращаем то, что удалось загрузить
        pass
    return rules


class LinterEngine:
    """
    Движок линтера, координирующий сбор файлов, загрузку правил и их выполнение.
    """

    def __init__(self, config: dict[str, str | bool | list[str] | None]) -> None:
        """
        Инициализирует движок с переданной конфигурацией.

        Args:
            config: Словарь настроек линтера.
        """
        self.config = config
        self.base_dir = Path(str(config.get("base_dir") or os.getcwd())).resolve()

        # Безопасное приведение типов для ignore
        raw_ignore = config.get("ignore")
        if isinstance(raw_ignore, list):
            self.ignore_patterns = [str(item).replace("\\", "/") for item in raw_ignore]
        else:
            self.ignore_patterns = []

        self.strict = bool(config.get("strict", False))
        self.soft_mode = bool(config.get("soft_mode", False))
        self.staged = bool(config.get("staged", False))
        self.output_format = str(config.get("output_format") or "table")
        self.group_by = str(config.get("group_by") or "file")
        raw_exclude = config.get("exclude_rules")
        if isinstance(raw_exclude, list):
            self.exclude_rules = [str(item) for item in raw_exclude]
        else:
            self.exclude_rules = []
        self.rules: list[Rule] = []
        self._file_lines_cache: dict[str, list[str]] = {}

    def _get_file_line(self, file_path: str, line_number: int) -> str | None:
        """
        Возвращает строку из файла по 1-индексному номеру строки с использованием кэша.
        Безопасно обрабатывает ошибки чтения файлов и некорректные номера строк.
        """
        if not file_path or line_number < 1:
            return None

        try:
            resolved_path = str(Path(file_path).resolve())
        except Exception:
            return None

        if resolved_path not in self._file_lines_cache:
            try:
                with open(resolved_path, "r", encoding="utf-8", errors="ignore") as f:
                    self._file_lines_cache[resolved_path] = f.readlines()
            except Exception:
                self._file_lines_cache[resolved_path] = []

        lines = self._file_lines_cache[resolved_path]
        if 1 <= line_number <= len(lines):
            return lines[line_number - 1]
        return None

    def load_rules(self) -> None:
        """
        Загружает правила (встроенные и кастомные).
        """
        from .rules import (
            APIMapHashRule,
            APIMapRule,
            ChutilsIntegrationRule,
            CodeDecompositionRule,
            DocstringQualityRule,
            EnvSyncRule,
            ExportConsistencyRule,
            FileDependencySyncRule,
            LinterCoverageRule,
            ManifestRule,
            SecurityHardcodeRule,
            UpgradeCheckRule,
        )

        # Регистрируем встроенные правила
        self.rules = [
            ManifestRule(),
            DocstringQualityRule(),
            SecurityHardcodeRule(),
            ChutilsIntegrationRule(),
            APIMapRule(),
            EnvSyncRule(),
            CodeDecompositionRule(),
            APIMapHashRule(),
            FileDependencySyncRule(),
            UpgradeCheckRule(),
            LinterCoverageRule(),
            ExportConsistencyRule(),
        ]

        # Загружаем кастомные правила
        custom_path = self.config.get("custom_rules_path")
        if isinstance(custom_path, str) and custom_path:
            abs_custom_path = Path(self.base_dir) / custom_path
            if abs_custom_path.exists():
                self.rules.extend(load_custom_rules(str(abs_custom_path)))

    def should_ignore(self, path: Path) -> bool:
        """
        Проверяет, должен ли данный путь быть проигнорирован.

        Args:
            path: Проверяемый путь.

        Returns:
            True, если путь соответствует какому-либо шаблону игнорирования.
        """
        try:
            rel_path = path.relative_to(self.base_dir)
        except ValueError:
            return False

        # Приводим путь к универсальному Unix-виду с "/"
        rel_path_str = str(rel_path).replace("\\", "/")

        for pattern in self.ignore_patterns:
            if not pattern:
                continue

            # Нормализуем шаблон
            norm_pattern = pattern.replace("\\", "/").strip("/")

            # Проверка точного совпадения сегментов папок (чтобы 'docs' не игнорировал 'docs/api.md', если не указан glob)
            for part in rel_path.parts:
                if part == norm_pattern or fnmatch.fnmatch(part, norm_pattern):
                    return True

            if fnmatch.fnmatch(rel_path_str, norm_pattern) or fnmatch.fnmatch(
                rel_path_str, f"{norm_pattern}/*"
            ):
                return True
        return False

    def collect_files(self) -> list[str]:
        """
        Собирает все неигнорируемые файлы в проекте (учитывая флаг staged).

        Returns:
            Список абсолютных путей к файлам.
        """
        if self.staged:
            return self.collect_staged_files()
        return self.collect_all_files()

    def collect_staged_files(self) -> list[str]:
        """
        Собирает список измененных и добавленных файлов, подготовленных к коммиту (staged) в Git.

        Returns:
            Список абсолютных путей к файлам.
        """
        import subprocess

        from chutils.cli_utils import get_console

        console = get_console()

        try:
            cmd = ["git", "diff", "--cached", "--name-only", "--diff-filter=d"]
            result = subprocess.run(
                cmd, cwd=str(self.base_dir), capture_output=True, text=True, check=True
            )
            relative_paths = [
                line.strip() for line in result.stdout.splitlines() if line.strip()
            ]

            absolute_paths: list[str] = []
            for rel_path in relative_paths:
                file_path = Path(self.base_dir) / rel_path
                if not self.should_ignore(file_path):
                    absolute_paths.append(str(file_path.resolve()))
            return absolute_paths
        except (subprocess.SubprocessError, FileNotFoundError) as e:
            console.print(
                f"[yellow]⚠ Предупреждение: не удалось получить список staged файлов через Git ({e}). "
                f"Выполняется полное сканирование.[/yellow]"
            )
            return self.collect_all_files()

    def collect_all_files(self) -> list[str]:
        """
        Собирает абсолютно все неигнорируемые файлы в проекте.

        Returns:
            Список абсолютных путей к файлам.
        """
        all_files: list[str] = []
        for root, dirs, filenames in os.walk(self.base_dir):
            pruned_dirs: list[str] = []
            for d in dirs:
                dir_path = Path(root) / d
                if not self.should_ignore(dir_path):
                    pruned_dirs.append(d)
            dirs[:] = pruned_dirs

            for filename in filenames:
                file_path = Path(root) / filename
                if not self.should_ignore(file_path):
                    all_files.append(str(file_path.resolve()))
        return all_files

    def run(self) -> list[LintResult]:
        """
        Запускает все включенные правила на собранных файлах.

        Returns:
            Список результатов проверок с найденными ошибками и предупреждениями.
        """
        if not self.rules:
            self.load_rules()
        files = self.collect_files()

        results: list[LintResult] = []
        # Фильтруем правила, если в конфигурации явно задан список активных правил
        config_rules = self.config.get("rules")
        enabled_names: list[str] = []
        if isinstance(config_rules, list):
            enabled_names = [str(name) for name in config_rules]

        for rule in self.rules:
            if enabled_names and rule.name not in enabled_names:
                continue
            if self.exclude_rules and rule.name in self.exclude_rules:
                continue

            try:
                rule.staged = self.staged
                rule.config = self.config
                rule_results = rule.check(str(self.base_dir), files)
                results.extend(rule_results)
            except Exception as e:
                results.append(
                    LintResult(
                        rule_name=rule.name,
                        message=f"Ошибка при выполнении правила {rule.name}: {e!s}",
                        severity="error",
                    )
                )

        # Фильтруем результаты на основе комментариев инлайн-игнорирования
        filtered_results: list[LintResult] = []
        for r in results:
            if not r.file_path or r.line_number is None:
                filtered_results.append(r)
                continue

            ignored = False
            for ln in (r.line_number, r.line_number - 1):
                line_text = self._get_file_line(r.file_path, ln)
                if not line_text:
                    continue

                match = IGNORE_PATTERN.search(line_text)
                if match:
                    rules_str = match.group(1)
                    rules_list = [rule.strip().lower() for rule in rules_str.split(",")]
                    if "all" in rules_list or r.rule_name.lower() in rules_list:
                        ignored = True
                        break

            if not ignored:
                filtered_results.append(r)

        return filtered_results

    def print_results(self, results: list[LintResult]) -> bool:
        """
        Выводит результаты работы линтера в консоль и возвращает статус завершения.

        Args:
            results: Список результатов.

        Returns:
            True, если проверка успешна (нет критических ошибок в строгом режиме/обычном),
            False в противном случае.
        """
        from chutils.cli_utils import get_console
        from chutils.env import RICH_AVAILABLE

        console = get_console()

        if not results:
            console.print(
                "[green]✓ Все проверки пройдены! Код готов к работе с AI.[/green]"
            )
            return True

        # Считаем количество ошибок и предупреждений
        errors_count = 0
        warnings_count = 0
        for r in results:
            if r.severity == "error":
                errors_count += 1
            elif r.rule_name != "APIMapHashRule":
                warnings_count += 1

        # Определяем относительный путь для удобства вывода
        def get_rel_path(p: str | None) -> str:
            if not p:
                return "Глобальные проверки"
            try:
                return str(Path(p).relative_to(self.base_dir))
            except ValueError:
                return p

        # 1. Табличный вывод (при доступности rich)
        if self.output_format == "table" and RICH_AVAILABLE:
            from rich.table import Table

            if self.group_by == "rule":
                # Группировка по правилам (типам ошибок)
                by_rule: dict[str, list[LintResult]] = {}
                for r in results:
                    by_rule.setdefault(r.rule_name, []).append(r)

                for rule_name, rule_results in sorted(by_rule.items()):
                    # Выводим имя правила как заголовок группы
                    console.print(f"\n[bold blue]Правило: {rule_name}[/bold blue]")
                    table = Table(box=None, show_header=True, collapse_padding=True)
                    table.add_column("Файл:Строка", style="cyan", width=40)
                    table.add_column("Важность", width=12)
                    table.add_column("Описание / Рекомендация", style="dim")

                    for r in sorted(
                        rule_results,
                        key=lambda x: (get_rel_path(x.file_path), x.line_number or 0),
                    ):
                        color = "red" if r.severity == "error" else "yellow"
                        sev_str = f"[{color}]{r.severity.upper()}[/{color}]"
                        loc = get_rel_path(r.file_path)
                        if r.line_number is not None:
                            loc += f":{r.line_number}"

                        msg = r.message
                        if r.fix_suggestion:
                            msg += f"\n[dim italic]Рекомендация: {r.fix_suggestion}[/dim italic]"

                        table.add_row(loc, sev_str, msg)
                    console.print(table)
            else:
                # Группировка по файлам (по умолчанию)
                by_file: dict[str, list[LintResult]] = {}
                for r in results:
                    by_file.setdefault(get_rel_path(r.file_path), []).append(r)

                for file_rel, file_results in sorted(by_file.items()):
                    # Выводим путь к файлу как заголовок группы
                    file_link = (
                        f"[link={file_rel}]{file_rel}[/link]"
                        if file_rel != "Глобальные проверки"
                        else file_rel
                    )
                    console.print(f"\n[bold cyan]Файл: {file_link}[/bold cyan]")
                    table = Table(box=None, show_header=True, collapse_padding=True)
                    table.add_column(
                        "Строка", style="magenta", width=12, justify="right"
                    )
                    table.add_column("Важность", width=12)
                    table.add_column("Правило", style="blue", width=25)
                    table.add_column("Описание / Рекомендация")

                    for r in sorted(
                        file_results, key=lambda x: (x.line_number or 0, x.rule_name)
                    ):
                        color = "red" if r.severity == "error" else "yellow"
                        sev_str = f"[{color}]{r.severity.upper()}[/{color}]"
                        if (
                            r.line_number is not None
                            and file_rel != "Глобальные проверки"
                        ):
                            target_loc = f"{file_rel}:{r.line_number}"
                            line_str = f"[link={target_loc}]{r.line_number}[/link]"
                        elif r.line_number is not None:
                            line_str = str(r.line_number)
                        else:
                            line_str = "-"

                        msg = r.message
                        if r.fix_suggestion:
                            msg += f"\n[dim italic]Рекомендация: {r.fix_suggestion}[/dim italic]"

                        table.add_row(line_str, sev_str, r.rule_name, msg)
                    console.print(table)

        # 2. Обычный текстовый вывод (default или при отсутствии rich)
        else:
            # Сортируем в зависимости от группировки
            if self.group_by == "rule":
                sorted_results = sorted(
                    results,
                    key=lambda r: (
                        r.rule_name,
                        get_rel_path(r.file_path),
                        r.line_number or 0,
                    ),
                )
            else:
                sorted_results = sorted(
                    results,
                    key=lambda r: (
                        get_rel_path(r.file_path),
                        r.severity,
                        r.line_number or 0,
                    ),
                )

            for r in sorted_results:
                color = "red" if r.severity == "error" else "yellow"
                severity_str = f"[{color}]{r.severity.upper()}[/{color}]"

                loc_str = ""
                if r.file_path:
                    rel_file = get_rel_path(r.file_path)
                    loc_str = f"{rel_file}"
                    if r.line_number is not None:
                        loc_str += f":{r.line_number}"
                    loc_str = f"[cyan]{loc_str}[/cyan]: "

                rule_str = f"[blue][{r.rule_name}][/blue]"
                console.print(f"{loc_str}{severity_str} {rule_str} {r.message}")
                if r.fix_suggestion:
                    console.print(f"    [dim]Рекомендация: {r.fix_suggestion}[/dim]")

        console.print()
        console.rule("Итоги аудита")
        summary_msg = f"Найдено проблем: {len(results)} (Ошибок: {errors_count}, Предупреждений: {warnings_count})"
        if errors_count > 0:
            console.print(f"[red]✗ {summary_msg}[/red]")
        else:
            console.print(f"[yellow]⚠ {summary_msg}[/yellow]")

        if self.soft_mode:
            return True
        if errors_count > 0:
            return False
        return not (self.strict and warnings_count > 0)
