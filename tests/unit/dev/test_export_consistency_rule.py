"""Тесты правила согласованности публичных экспортов."""

from __future__ import annotations

from pathlib import Path

from chutils.dev.rules.export_consistency import ExportConsistencyRule


def _create_valid_project(tmp_path: Path) -> None:
    pkg = tmp_path / "src" / "chutils"
    http = pkg / "http"
    http.mkdir(parents=True)
    (pkg / "__init__.py").write_text(
        "_LAZY_MAPPING = {\n"
        "    'Thing': ('.http', 'Thing'),\n"
        "    'helper': ('.http', 'helper'),\n"
        "    'http': ('.http', None),\n"
        "}\n\n"
        "__all__ = list(_LAZY_MAPPING.keys()) + ['init']\n",
        encoding="utf-8",
    )
    (pkg / "__init__.pyi").write_text(
        "from .http import Thing as Thing\n"
        "from .http import helper as helper\n"
        "from . import http as http\n"
        "def init(base_dir: str) -> None: ...\n",
        encoding="utf-8",
    )
    (http / "__init__.py").write_text(
        "class Thing:\n    pass\n\n"
        "def helper() -> None:\n    pass\n\n"
        "__all__ = ['Thing', 'helper']\n",
        encoding="utf-8",
    )


def test_export_consistency_rule_valid_project(tmp_path: Path) -> None:
    """Согласованный проект не даёт предупреждений."""
    _create_valid_project(tmp_path)
    results = ExportConsistencyRule().check(str(tmp_path), [])
    assert results == []


def test_export_consistency_rule_missing_pyi_declaration(tmp_path: Path) -> None:
    """Правило находит публичное имя, отсутствующее в .pyi."""
    _create_valid_project(tmp_path)
    pyi = tmp_path / "src" / "chutils" / "__init__.pyi"
    pyi.write_text(
        pyi.read_text(encoding="utf-8").replace(
            "from .http import Thing as Thing\n", ""
        ),
        encoding="utf-8",
    )

    results = ExportConsistencyRule().check(str(tmp_path), [])

    assert any("Thing" in result.message and "__init__.pyi" in result.message for result in results)


def test_export_consistency_rule_missing_all_member_import(tmp_path: Path) -> None:
    """Правило находит имя в __all__ подпакета без импорта/определения."""
    _create_valid_project(tmp_path)
    http_init = tmp_path / "src" / "chutils" / "http" / "__init__.py"
    http_init.write_text(
        "class Thing:\n    pass\n\n__all__ = ['Thing', 'missing_name']\n",
        encoding="utf-8",
    )

    results = ExportConsistencyRule().check(str(tmp_path), [])

    assert any("missing_name" in result.message for result in results)


def test_export_consistency_rule_mapping_target_not_in_all(tmp_path: Path) -> None:
    """Правило находит атрибут _LAZY_MAPPING вне __all__ целевого модуля."""
    _create_valid_project(tmp_path)
    http_init = tmp_path / "src" / "chutils" / "http" / "__init__.py"
    http_init.write_text(
        "class Thing:\n    pass\n\n"
        "def helper() -> None:\n    pass\n\n"
        "__all__ = ['Thing']\n",
        encoding="utf-8",
    )

    results = ExportConsistencyRule().check(str(tmp_path), [])

    assert any("helper" in result.message and "__all__" in result.message for result in results)


def test_export_consistency_rule_missing_root_all_key(tmp_path: Path) -> None:
    """Правило находит ключ _LAZY_MAPPING, отсутствующий в корневом __all__."""
    _create_valid_project(tmp_path)
    root = tmp_path / "src" / "chutils" / "__init__.py"
    root.write_text(
        root.read_text(encoding="utf-8").replace(
            "__all__ = list(_LAZY_MAPPING.keys()) + ['init']",
            "__all__ = ['Thing', 'http', 'init']",
        ),
        encoding="utf-8",
    )

    results = ExportConsistencyRule().check(str(tmp_path), [])

    assert any("helper" in result.message and "__all__" in result.message for result in results)
