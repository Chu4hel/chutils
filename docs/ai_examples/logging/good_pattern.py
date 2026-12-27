"""
Паттерн: Использование chutils.setup_logger, контекста и безопасного логирования.
"""

from __future__ import annotations

from chutils import bind_context, setup_logger, unbind_context

# Инициализируем настроенный логгер библиотеки chutils
logger = setup_logger(name="transaction_service")


def _run_payment_and_log_error() -> None:
    """Выполняет эмуляцию оплаты и логирует ошибку вне кадра с секретом."""
    try:
        # Эмуляция выполнения логики
        raise ZeroDivisionError("Сбой шлюза оплаты")
    except ZeroDivisionError:
        # Хорошо: Использование logger.exception автоматически добавляет
        # полный traceback ошибки в лог, что критично для отладки.
        # В этом кадре нет token, поэтому RichHandler с tracebacks_show_locals=True
        # не выведет секрет среди локальных переменных.
        logger.exception("Ошибка при выполнении транзакции")
        raise


def process_transaction(user_id: str, token: str, amount: float) -> None:
    """Обрабатывает финансовую транзакцию пользователя.

    Args:
        user_id: Уникальный идентификатор пользователя.
        token: Секретный токен авторизации (не выводится в лог).
        amount: Сумма транзакции.
    """
    # 1. Привязываем контекст: bind_context возвращает Token, а не context manager,
    # поэтому снимаем контекст через unbind_context в finally.
    # Все логи, созданные до снятия контекста, получат extra поля автоматически.
    token_ctx = bind_context(user_id=user_id, action="process_transaction")
    try:
        # Хорошо: Ленивое форматирование логов (передаем параметры как extra/args)
        logger.info("Начало обработки транзакции на сумму: %s", amount)

        # Хорошо: секретный токен не попадает в лог.
        # SecretMaskingFilter маскирует только заранее зарегистрированные маски
        # (register_secret_mask/add_mask) и настроенные паттерны, а не любые
        # значения рядом со словом "token". Не логируйте секреты.

        # PII-паттерны (email, phone, credit_card, ssn) по умолчанию НЕ активны.
        # Для их маскирования включите use_predefined_patterns=["email", "phone"]
        # или use_predefined_masking в секции [Logging] конфигурации.

        # Выносим логирование исключения в отдельную функцию без token,
        # чтобы Rich traceback с show_locals не раскрыл секрет.
        _run_payment_and_log_error()
    finally:
        unbind_context(token_ctx)
