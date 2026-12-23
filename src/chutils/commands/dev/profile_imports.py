"""
Подкоманда CLI для профилирования времени импортов.
"""

from __future__ import annotations

import argparse
import sys
from typing import Any

from chutils.commands.dev.base import SubCommand


class ProfileImportsSubCommand(SubCommand):
    """
    Подкоманда dev profile-imports для анализа холодного старта и импортов модулей.
    """

    def register(self, subparsers: argparse._SubParsersAction[Any]) -> None:
        """Регистрирует подкоманду profile-imports в argparse.

        Args:
            subparsers: Объект subparsers для добавления подкоманд.
        """
        profile_parser = subparsers.add_parser(
            "profile-imports",
            help="Профилировать время холодного старта и импорта модулей",
            description="Запускает профилирование времени импорта с флагом -X importtime, анализирует вывод и отображает дерево импортов или таблицы зависимостей.",
            formatter_class=argparse.RawDescriptionHelpFormatter,
            epilog="""Примеры использования:
  chutils dev profile-imports
  chutils dev profile-imports chutils.logger -t 0.5
  chutils dev profile-imports --table
  chutils dev profile-imports --json
""",
        )
        profile_parser.add_argument(
            "target",
            nargs="?",
            default="chutils",
            help="Имя целевого модуля или путь к файлу для импорта (по умолчанию: chutils)",
        )
        profile_parser.add_argument(
            "-t",
            "--threshold",
            type=float,
            default=1.0,
            help="Порог времени импорта в миллисекундах для скрытия мелких веток (по умолчанию: 1.0)",
        )
        profile_parser.add_argument(
            "--table",
            action="store_true",
            help="Вывести плоскую таблицу импортов, отсортированную по собственному времени",
        )
        profile_parser.add_argument(
            "--json",
            action="store_true",
            help="Вывести распарсенную структуру данных в формате JSON",
        )
        profile_parser.set_defaults(handler=self.handle)

    def handle(self, args: argparse.Namespace) -> None:
        """Обработчик выполнения профилирования.

        Args:
            args: Объект Namespace с аргументами командной строки.
        """
        # Бизнес-логику импортируем из chutils.dev.profile_imports
        from chutils.dev.profile_imports import profile_imports

        try:
            profile_imports(
                target=args.target,
                threshold_ms=args.threshold,
                as_table=args.table,
                as_json=args.json,
                console=self.console,
            )
        except Exception as e:
            self.err_console.print(
                f"[bold red]Ошибка при профилировании импортов:[/bold red] {e}"
            )
            sys.exit(1)
        sys.exit(0)
