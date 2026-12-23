from __future__ import annotations

import argparse
from typing import Any

from ..base import BaseCommand
from .base import SubCommand


def get_subcommands() -> list[type[SubCommand]]:
    """Возвращает список всех классов подкоманд dev с ленивой загрузкой.

    Returns:
        Список классов, унаследованных от SubCommand.
    """
    from .ai_lint import AiLintSubCommand
    from .chat_context import ChatContextSubCommand
    from .clean import CleanSubCommand
    from .dashboard import DashboardSubCommand
    from .diagnostics import DiagnosticsSubCommand
    from .few_shot import FewShotSubCommand
    from .generate_context import GenerateContextSubCommand
    from .hooks import HooksSubCommand
    from .lock import LockSubCommand
    from .mock import MockSubCommand
    from .profile_imports import ProfileImportsSubCommand
    from .scaffold import ScaffoldSubCommand
    from .setup_github_actions import SetupGithubActionsSubCommand
    from .sync_env import SyncEnvSubCommand
    from .watch import WatchSubCommand

    return [
        GenerateContextSubCommand,
        AiLintSubCommand,
        ChatContextSubCommand,
        ScaffoldSubCommand,
        MockSubCommand,
        HooksSubCommand,
        FewShotSubCommand,
        DiagnosticsSubCommand,
        SyncEnvSubCommand,
        ProfileImportsSubCommand,
        DashboardSubCommand,
        SetupGithubActionsSubCommand,
        CleanSubCommand,
        WatchSubCommand,
        LockSubCommand,
    ]


class DevCommand(BaseCommand):
    """
    Команды для разработки и интеграции с AI.

    Позволяет генерировать контекстные данные о библиотеке для LLM.
    """

    def register(self, subparsers: argparse._SubParsersAction[Any]) -> None:
        """Регистрирует команду dev и её подкоманды в argparse.

        Args:
            subparsers: Объект subparsers для добавления подкоманд.
        """
        dev_parser = subparsers.add_parser(
            "dev",
            help="Инструменты разработчика и AI-контекст",
            description="Команды для генерации документации и контекста для LLM/AI агентов.",
        )
        dev_parser.set_defaults(handler=self.handle)
        dev_subparsers = dev_parser.add_subparsers(
            dest="subcommand", help="Доступные действия"
        )

        for subcommand_cls in get_subcommands():
            subcommand_cls().register(dev_subparsers)

    def handle(self, args: argparse.Namespace) -> None:
        """Вызывается, если подкоманда не указана.

        Args:
            args: Объект Namespace с аргументами командной строки.
        """
        self.console.print(
            "Используйте 'chutils dev --help' для просмотра доступных подкоманд."
        )
