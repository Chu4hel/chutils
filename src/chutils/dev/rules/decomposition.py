from __future__ import annotations

import ast
import io
import re
import tokenize

from ..ai_lint import LintResult, Rule


class CodeDecompositionRule(Rule):
    """
    Правило контроля размера файлов (LOC) и количества классов.
    """

    name = "CodeDecompositionRule"
    description = "Проверяет размер файлов (LOC) и количество классов в них для стимулирования своевременной декомпозиции кода."
    severity = "warn"

    _DIRECTIVE_PREFIX_RE = re.compile(r"^#\s*chutils:\s*(.+)$", re.IGNORECASE)
    _OVERRIDE_PARAM_RE = re.compile(
        r"\b(max_file_classes|max_file_lines)\s*=\s*(\d+)\b", re.IGNORECASE
    )

    @classmethod
    def _extract_inline_overrides(cls, content: str) -> dict[str, int]:
        """Извлекает локальные переопределения порогов из комментариев файла.

        Поддерживает директивы вида:
            ``# chutils: max_file_classes=10``
            ``# chutils: max_file_classes=10, max_file_lines=900``

        Args:
            content: Исходный текст Python-файла.

        Returns:
            Словарь с переопределёнными параметрами (``max_file_classes``, ``max_file_lines``).
        """
        comments: list[str] = []
        try:
            for tok in tokenize.generate_tokens(io.StringIO(content).readline):
                if tok.type == tokenize.COMMENT:
                    comments.append(tok.string)
        except (tokenize.TokenError, IndentationError):
            comments = [
                line.strip()
                for line in content.splitlines()
                if line.lstrip().startswith("#")
            ]

        overrides: dict[str, int] = {}
        for comment in comments:
            prefix_match = cls._DIRECTIVE_PREFIX_RE.match(comment.strip())
            if not prefix_match:
                continue
            body = prefix_match.group(1)
            for key, val in cls._OVERRIDE_PARAM_RE.findall(body):
                overrides[key.lower()] = int(val)

        return overrides

    def check(self, base_dir: str, files: list[str]) -> list[LintResult]:
        """Выполняет проверку размера файлов и количества классов.

        Args:
            base_dir: Путь к корню проверяемого проекта.
            files: Список путей к файлам проекта.

        Returns:
            Список найденных предупреждений по размеру/классам.
        """
        results: list[LintResult] = []

        # Загружаем настройки из конфигурации
        config = getattr(self, "config", {}) or {}
        max_file_lines = config.get("max_file_lines", 700)
        max_file_classes = config.get("max_file_classes", 5)
        exclude_docstrings = bool(config.get("decomposition_exclude_docstrings", False))
        docstrings_weight = float(config.get("decomposition_docstrings_weight", 1.0))
        exclude_imports = bool(config.get("decomposition_exclude_imports", False))
        imports_weight = float(config.get("decomposition_imports_weight", 1.0))

        for file_path in files:
            if not file_path.endswith(".py"):
                continue

            try:
                with open(file_path, encoding="utf-8") as f:
                    content = f.read()
            except (OSError, UnicodeDecodeError):
                continue

            # 1. Проверяем инлайн-игнорирование
            ignore_matches = re.findall(
                r"#\s*chutils:\s*ignore\s*\[\s*([^\]]+)\s*\]", content, re.IGNORECASE
            )
            should_skip = False
            for val in ignore_matches:
                rules_list = [rule.strip().lower() for rule in val.split(",")]
                if "all" in rules_list or "codedecompositionrule" in rules_list:
                    should_skip = True
                    break
            if should_skip:
                continue

            # 1.5. Локальные переопределения порогов через # chutils: max_file_classes=...
            overrides = self._extract_inline_overrides(content)
            file_max_lines = overrides.get("max_file_lines", max_file_lines)
            file_max_classes = overrides.get("max_file_classes", max_file_classes)

            # 2. Парсим AST для подсчета классов и определения диапазонов docstrings и imports
            class_count = 0
            docstring_ranges: list[tuple[int, int]] = []
            import_ranges: list[tuple[int, int]] = []

            def _is_string_constant(n: ast.AST) -> bool:
                if isinstance(n, ast.Constant):
                    return isinstance(n.value, str)
                # Fallback для старых версий Python
                return bool(hasattr(ast, "Str") and isinstance(n, ast.Str))

            try:
                tree = ast.parse(content)
                # Собираем docstrings модуля
                if tree.body:
                    first = tree.body[0]
                    if isinstance(first, ast.Expr) and _is_string_constant(first.value):
                        start = getattr(first, "lineno", None)
                        end = getattr(first, "end_lineno", None)
                        if start is not None and end is not None:
                            docstring_ranges.append((start, end))

                for node in ast.walk(tree):
                    if isinstance(node, ast.ClassDef):
                        class_count += 1
                        # Собираем docstrings класса
                        if node.body:
                            first = node.body[0]
                            if isinstance(first, ast.Expr) and _is_string_constant(
                                first.value
                            ):
                                start = getattr(first, "lineno", None)
                                end = getattr(first, "end_lineno", None)
                                if start is not None and end is not None:
                                    docstring_ranges.append((start, end))
                    elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                        # Собираем docstrings функций
                        if node.body:
                            first = node.body[0]
                            if isinstance(first, ast.Expr) and _is_string_constant(
                                first.value
                            ):
                                start = getattr(first, "lineno", None)
                                end = getattr(first, "end_lineno", None)
                                if start is not None and end is not None:
                                    docstring_ranges.append((start, end))
                    elif isinstance(node, (ast.Import, ast.ImportFrom)):
                        start = getattr(node, "lineno", None)
                        end = getattr(node, "end_lineno", None)
                        if start is not None:
                            import_ranges.append((start, end if end is not None else start))
            except Exception:
                # Если синтаксическая ошибка, пропускаем AST-анализ, но классы и docstring/import фильтрацию пропускаем
                pass

            # 3. Подсчет строк кода с учетом веса docstrings и imports
            lines = content.splitlines()
            total_lines = len(lines)

            # Определяем, какие строки относятся к docstrings и imports (1-indexed)
            docstring_lines_set = set()
            for start, end in docstring_ranges:
                for idx in range(start, end + 1):
                    docstring_lines_set.add(idx)

            import_lines_set = set()
            for start, end in import_ranges:
                for idx in range(start, end + 1):
                    import_lines_set.add(idx)

            # Вычисляем взвешенное количество строк
            weighted_line_count = 0.0
            for idx in range(1, total_lines + 1):
                if idx in docstring_lines_set:
                    if exclude_docstrings:
                        continue
                    weighted_line_count += docstrings_weight
                elif idx in import_lines_set:
                    if exclude_imports:
                        continue
                    weighted_line_count += imports_weight
                else:
                    weighted_line_count += 1.0

            # Округляем до целого для наглядности в выводе
            line_count = int(weighted_line_count)

            # Проверка превышения количества строк
            if line_count > file_max_lines:
                results.append(
                    LintResult(
                        rule_name=self.name,
                        message=f"Файл превышает ограничение по размеру: {line_count} строк (максимум {file_max_lines}).",
                        severity=self.severity,
                        file_path=file_path,
                        line_number=1,
                        fix_suggestion="Разделите файл на несколько меньших модулей.",
                    )
                )

            # Проверка превышения количества классов
            if class_count > file_max_classes:
                results.append(
                    LintResult(
                        rule_name=self.name,
                        message=f"Файл содержит слишком много классов: {class_count} (максимум {file_max_classes}).",
                        severity=self.severity,
                        file_path=file_path,
                        line_number=1,
                        fix_suggestion="Разнесите классы по отдельным файлам.",
                    )
                )

        return results
