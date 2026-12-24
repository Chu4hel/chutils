"""
Правило согласованности публичных экспортов пакета.

Проверяет связь между корневым `_LAZY_MAPPING`, `__all__` пакетов и
корневым файлом заглушки `.pyi`, предотвращая дрейф публичного API.
"""

from __future__ import annotations

import ast
from pathlib import Path

from ..ai_lint import LintResult, Rule


class ExportConsistencyRule(Rule):
    """Проверяет согласованность `_LAZY_MAPPING`, `__all__` и корневого `.pyi`."""

    name = "ExportConsistencyRule"
    description = (
        "Проверяет согласованность корневого _LAZY_MAPPING, __all__ пакетов "
        "и объявлений в корневом __init__.pyi."
    )
    severity = "warn"

    def check(self, base_dir: str, files: list[str]) -> list[LintResult]:
        """Выполняет проверку согласованности публичных экспортов.

        Args:
            base_dir: Путь к корню проверяемого проекта.
            files: Список файлов (не используется: проверяются метаданные пакета).

        Returns:
            Список найденных расхождений публичного API.
        """
        results: list[LintResult] = []
        base_path = Path(base_dir)
        pkg_path = base_path / "src" / "chutils"
        root_init = pkg_path / "__init__.py"
        if not root_init.exists():
            return results

        root_tree = self._parse(root_init, results)
        if root_tree is None:
            return results

        mapping = self._extract_mapping(root_tree)
        if mapping is None:
            results.append(
                LintResult(
                    rule_name=self.name,
                    message="Не удалось найти статический словарь _LAZY_MAPPING.",
                    severity=self.severity,
                    file_path=str(root_init.resolve()),
                    line_number=1,
                    fix_suggestion="Задайте _LAZY_MAPPING литералом словаря.",
                )
            )
            return results

        root_all = self._extract_root_all(root_tree, set(mapping))
        if root_all is None:
            results.append(
                LintResult(
                    rule_name=self.name,
                    message="Не удалось определить состав корневого __all__.",
                    severity=self.severity,
                    file_path=str(root_init.resolve()),
                    line_number=1,
                    fix_suggestion="Используйте список или выражение list(_LAZY_MAPPING.keys()) + [...].",
                )
            )
            return results

        for name in sorted(set(mapping) - root_all):
            results.append(
                LintResult(
                    rule_name=self.name,
                    message=f"Имя '{name}' отсутствует в корневом __all__.",
                    severity=self.severity,
                    file_path=str(root_init.resolve()),
                    line_number=1,
                    fix_suggestion="Добавьте имя в __all__ или удалите его из _LAZY_MAPPING.",
                )
            )

        # Проверяем, что цели _LAZY_MAPPING существуют и входят в __all__ подмодулей
        for name, target in sorted(mapping.items()):
            module_name, attr_name = target
            if attr_name is None or not module_name.startswith("."):
                continue
            target_path = self._resolve_module(pkg_path, module_name)
            if target_path is None or not target_path.exists():
                results.append(
                    LintResult(
                        rule_name=self.name,
                        message=(
                            f"Цель '{name}' из _LAZY_MAPPING указывает на "
                            f"несуществующий модуль '{module_name}'."
                        ),
                        severity=self.severity,
                        file_path=str(root_init.resolve()),
                        line_number=1,
                    )
                )
                continue
            target_tree = self._parse(target_path, results)
            if target_tree is None:
                continue
            target_all = self._get_all_list(target_tree)
            if target_all is not None and attr_name not in target_all:
                results.append(
                    LintResult(
                        rule_name=self.name,
                        message=(
                            f"Атрибут '{attr_name}' из _LAZY_MAPPING отсутствует "
                            f"в __all__ модуля '{module_name}'."
                        ),
                        severity=self.severity,
                        file_path=str(root_init.resolve()),
                        line_number=1,
                        fix_suggestion="Добавьте атрибут в __all__ целевого модуля.",
                    )
                )

        # Проверяем __all__ всех подпакетов без собственного ленивого __getattr__
        for init_path in pkg_path.glob("*/__init__.py"):
            if init_path == root_init:
                continue
            tree = self._parse(init_path, results)
            if tree is None:
                continue
            if self._defines_getattr(tree):
                continue
            all_names = self._get_all_list(tree)
            if all_names is None:
                continue
            if len(all_names) != len(set(all_names)):
                results.append(
                    LintResult(
                        rule_name=self.name,
                        message="В __all__ обнаружены дублирующиеся имена.",
                        severity=self.severity,
                        file_path=str(init_path.resolve()),
                        line_number=1,
                    )
                )
            defined = self._defined_names(tree)
            for exported in sorted(set(all_names) - defined):
                results.append(
                    LintResult(
                        rule_name=self.name,
                        message=(
                            f"Имя '{exported}' указано в __all__, но отсутствует "
                            "среди импортов и определений модуля."
                        ),
                        severity=self.severity,
                        file_path=str(init_path.resolve()),
                        line_number=1,
                        fix_suggestion="Импортируйте или определите имя либо уберите его из __all__.",
                    )
                )

        # Проверяем, что корневой .pyi описывает все публичные имена из __all__
        pyi_path = pkg_path / "__init__.pyi"
        if not pyi_path.exists():
            results.append(
                LintResult(
                    rule_name=self.name,
                    message="Отсутствует файл заглушки src/chutils/__init__.pyi.",
                    severity=self.severity,
                    file_path=str(root_init.resolve()),
                    line_number=1,
                )
            )
        else:
            pyi_tree = self._parse(pyi_path, results)
            if pyi_tree is not None:
                declared = self._declared_stub_names(pyi_tree)
                for name in sorted(root_all - declared):
                    results.append(
                        LintResult(
                            rule_name=self.name,
                            message=f"Публичное имя '{name}' отсутствует в __init__.pyi.",
                            severity=self.severity,
                            file_path=str(pyi_path.resolve()),
                            line_number=1,
                            fix_suggestion=(
                                "Опишите имя или добавьте реэкспорт из целевого модуля в __init__.pyi."
                            ),
                        )
                    )

        return results

    @staticmethod
    def _parse(path: Path, results: list[LintResult]) -> ast.Module | None:
        try:
            return ast.parse(path.read_text(encoding="utf-8"))
        except (OSError, SyntaxError) as exc:
            results.append(
                LintResult(
                    rule_name=ExportConsistencyRule.name,
                    message=f"Не удалось разобрать '{path.name}': {exc}",
                    severity=ExportConsistencyRule.severity,
                    file_path=str(path.resolve()),
                    line_number=1,
                )
            )
            return None

    @staticmethod
    def _extract_mapping(tree: ast.Module) -> dict[str, tuple[str, str | None]] | None:
        for node in tree.body:
            if isinstance(node, ast.Assign) and any(
                isinstance(target, ast.Name) and target.id == "_LAZY_MAPPING"
                for target in node.targets
            ):
                try:
                    value = ast.literal_eval(node.value)
                except (ValueError, SyntaxError):
                    return None
                if isinstance(value, dict):
                    return value
        return None

    @staticmethod
    def _extract_root_all(
        tree: ast.Module, mapping_keys: set[str]
    ) -> set[str] | None:
        for node in tree.body:
            if not (
                isinstance(node, ast.Assign)
                and any(
                    isinstance(target, ast.Name) and target.id == "__all__"
                    for target in node.targets
                )
            ):
                continue
            return ExportConsistencyRule._eval_name_list(node.value, mapping_keys)
        return None

    @staticmethod
    def _eval_name_list(node: ast.AST, mapping_keys: set[str]) -> set[str] | None:
        if isinstance(node, (ast.List, ast.Tuple)):
            names: set[str] = set()
            for elt in node.elts:
                if isinstance(elt, ast.Constant) and isinstance(elt.value, str):
                    names.add(elt.value)
                else:
                    return None
            return names
        if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Add):
            left = ExportConsistencyRule._eval_name_list(node.left, mapping_keys)
            right = ExportConsistencyRule._eval_name_list(node.right, mapping_keys)
            if left is None or right is None:
                return None
            return left | right
        if (
            isinstance(node, ast.Call)
            and isinstance(node.func, ast.Name)
            and node.func.id == "list"
            and len(node.args) == 1
        ):
            inner = node.args[0]
            if (
                isinstance(inner, ast.Call)
                and isinstance(inner.func, ast.Attribute)
                and inner.func.attr == "keys"
                and isinstance(inner.func.value, ast.Name)
                and inner.func.value.id == "_LAZY_MAPPING"
            ):
                return set(mapping_keys)
        return None

    @staticmethod
    def _resolve_module(pkg_path: Path, module_name: str) -> Path | None:
        rel = module_name.lstrip(".")
        if not rel:
            return None
        parts = rel.split(".")
        py_path = pkg_path.joinpath(*parts).with_suffix(".py")
        if py_path.exists():
            return py_path
        return pkg_path.joinpath(*parts, "__init__.py")

    @staticmethod
    def _get_all_list(tree: ast.Module) -> list[str] | None:
        for node in tree.body:
            if isinstance(node, ast.Assign) and any(
                isinstance(target, ast.Name) and target.id == "__all__"
                for target in node.targets
            ):
                try:
                    value = ast.literal_eval(node.value)
                except (ValueError, SyntaxError):
                    return None
                if isinstance(value, list):
                    return [item for item in value if isinstance(item, str)]
            if isinstance(node, ast.AnnAssign) and isinstance(
                node.target, ast.Name
            ) and node.target.id == "__all__":
                try:
                    value = ast.literal_eval(node.value)  # type: ignore[arg-type]
                except (ValueError, SyntaxError):
                    return None
                if isinstance(value, list):
                    return [item for item in value if isinstance(item, str)]
        return None

    @staticmethod
    def _defines_getattr(tree: ast.Module) -> bool:
        return any(
            isinstance(node, ast.FunctionDef) and node.name == "__getattr__"
            for node in tree.body
        )

    @staticmethod
    def _defined_names(tree: ast.Module) -> set[str]:
        return ExportConsistencyRule._collect_stmt_names(tree.body)

    @staticmethod
    def _collect_stmt_names(statements: list[ast.stmt]) -> set[str]:
        names: set[str] = set()
        for node in statements:
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                names.add(node.name)
            elif isinstance(node, ast.Assign):
                for target in node.targets:
                    if isinstance(target, ast.Name):
                        names.add(target.id)
            elif isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name):
                names.add(node.target.id)
            elif isinstance(node, (ast.Import, ast.ImportFrom)):
                for alias in node.names:
                    names.add(alias.asname or alias.name.split(".")[0])
            elif isinstance(node, ast.Try):
                names |= ExportConsistencyRule._collect_stmt_names(node.body)
                names |= ExportConsistencyRule._collect_stmt_names(node.orelse)
                names |= ExportConsistencyRule._collect_stmt_names(node.finalbody)
                for handler in node.handlers:
                    names |= ExportConsistencyRule._collect_stmt_names(handler.body)
            elif isinstance(node, ast.If):
                names |= ExportConsistencyRule._collect_stmt_names(node.body)
                names |= ExportConsistencyRule._collect_stmt_names(node.orelse)
        return names

    @staticmethod
    def _declared_stub_names(tree: ast.Module) -> set[str]:
        return ExportConsistencyRule._defined_names(tree)
