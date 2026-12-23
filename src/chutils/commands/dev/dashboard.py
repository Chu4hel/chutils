"""
Подкоманда CLI для интерактивного TUI-дашборда CLI команд.
"""

from __future__ import annotations

import argparse
import sys
from typing import Any

from chutils.commands.dev.base import SubCommand


class DashboardSubCommand(SubCommand):
    """
    Подкоманда dev dashboard для интерактивного управления CLI-командами.
    """

    def register(self, subparsers: argparse._SubParsersAction[Any]) -> None:
        """Регистрирует подкоманду dashboard в argparse.

        Args:
            subparsers: Объект subparsers для добавления подкоманд.
        """
        dashboard_parser = subparsers.add_parser(
            "dashboard",
            help="Запустить интерактивный TUI-дашборд CLI команд",
            description="Отображает интерактивный консольный дашборд для просмотра, заполнения параметров и запуска CLI-команд проекта.",
        )
        dashboard_parser.set_defaults(handler=self.handle)

    def handle(self, args: argparse.Namespace) -> None:
        """Обработчик выполнения подкоманды.

        Args:
            args: Объект Namespace с аргументами командной строки.
        """
        from chutils.dev.dashboard import run_dashboard

        try:
            run_dashboard(console=self.console)
        except Exception as e:
            self.err_console.print(
                f"[bold red]Ошибка при работе дашборда:[/bold red] {e}"
            )
            sys.exit(1)
        sys.exit(0)
