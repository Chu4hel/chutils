"""Модели данных HTTP-клиента и сетевых конфигураций."""

from __future__ import annotations

import base64
from typing import Literal
from urllib.parse import unquote, urlsplit

from pydantic import BaseModel, Field

SUPPORTED_PROXY_PROTOCOLS: tuple[str, ...] = (
    "http",
    "https",
    "socks5",
    "socks4",
    "socks5h",
    "socks4a",
)


class ProxyConfig(BaseModel):
    """Конфигурация прокси-сервера с поддержкой аутентификации."""

    protocol: Literal["http", "https", "socks5", "socks4", "socks5h", "socks4a"] = (
        "http"
    )
    host: str
    port: int = Field(ge=1, le=65535)
    username: str | None = None
    password: str | None = None
    metadata: dict[str, str] = Field(default_factory=dict)

    @classmethod
    def from_string(
        cls,
        raw: str,
        default_protocol: Literal[
            "http", "https", "socks5", "socks4", "socks5h", "socks4a"
        ] = "http",
    ) -> ProxyConfig:
        """Парсит строку прокси в различных форматах в ProxyConfig.

        Поддерживает форматы:
        - URL со схемой: ``scheme://[user:pass@]host:port``
        - С авторизацией без схемы: ``user:pass@host:port``
        - Двоеточия: ``host:port:user:pass``
        - Короткий: ``host:port``

        Args:
            raw: Входная строка прокси.
            default_protocol: Протокол по умолчанию для форматов без схемы.

        Returns:
            Валидированный экземпляр ProxyConfig.

        Raises:
            ValueError: При пустой строке, неподдерживаемой схеме или невалидном порте.
        """
        text = (raw or "").strip()
        if not text:
            raise ValueError("Пустая строка прокси")

        if "://" in text:
            parsed = urlsplit(text)
            scheme = parsed.scheme.lower()
            if scheme not in SUPPORTED_PROXY_PROTOCOLS:
                raise ValueError(
                    f"Неподдерживаемая схема прокси '{scheme}'. "
                    f"Допустимые: {', '.join(SUPPORTED_PROXY_PROTOCOLS)}"
                )
            host = parsed.hostname
            if not host:
                raise ValueError("Некорректный URL прокси: отсутствует хост")
            port = parsed.port
            if port is None:
                raise ValueError("Некорректный URL прокси: укажите порт (host:port)")
            username = unquote(parsed.username) if parsed.username is not None else None
            password = unquote(parsed.password) if parsed.password is not None else None
            return cls(
                protocol=scheme,  # type: ignore[arg-type]
                host=host,
                port=port,
                username=username,
                password=password,
            )

        if "@" in text:
            parsed = urlsplit(f"{default_protocol}://{text}")
            host = parsed.hostname
            port = parsed.port
            if not host or port is None:
                raise ValueError(
                    f"Некорректный формат прокси '{text}': ожидается user:pass@host:port"
                )
            username = unquote(parsed.username) if parsed.username is not None else None
            password = unquote(parsed.password) if parsed.password is not None else None
            return cls(
                protocol=default_protocol,
                host=host,
                port=port,
                username=username,
                password=password,
            )

        parts = text.split(":")
        if len(parts) == 2:
            host, port_str = parts[0].strip(), parts[1].strip()
            if not host:
                raise ValueError("Некорректный формат прокси: отсутствует хост")
            try:
                port = int(port_str)
            except ValueError as exc:
                raise ValueError(f"Некорректный порт прокси '{port_str}'") from exc
            return cls(protocol=default_protocol, host=host, port=port)

        if len(parts) == 4:
            host, port_str, username, password = (
                parts[0].strip(),
                parts[1].strip(),
                parts[2],
                parts[3],
            )
            if not host:
                raise ValueError("Некорректный формат прокси: отсутствует хост")
            try:
                port = int(port_str)
            except ValueError as exc:
                raise ValueError(f"Некорректный порт прокси '{port_str}'") from exc
            return cls(
                protocol=default_protocol,
                host=host,
                port=port,
                username=username,
                password=password,
            )

        raise ValueError(
            f"Не удалось распознать формат прокси '{text}'. "
            "Используйте scheme://[user:pass@]host:port, host:port:user:pass или host:port"
        )

    @property
    def has_auth(self) -> bool:
        """Проверяет наличие учетных данных аутентификации."""
        return bool(self.username is not None and self.password is not None)

    @property
    def auth_str(self) -> str | None:
        """Возвращает строку аутентификации user:password или None."""
        if self.username is not None and self.password is not None:
            return f"{self.username}:{self.password}"
        return None

    @property
    def server_url(self) -> str:
        """Возвращает базовый URL прокси-сервера без учетных данных."""
        return f"{self.protocol}://{self.host}:{self.port}"

    @property
    def url(self) -> str:
        """Возвращает полный URL прокси с учетными данными, если они есть."""
        if self.has_auth:
            return f"{self.protocol}://{self.username}:{self.password}@{self.host}:{self.port}"
        return self.server_url

    @property
    def masked_url(self) -> str:
        """Возвращает безопасный URL для логирования со скрытым паролем."""
        if self.has_auth:
            return f"{self.protocol}://{self.username}:***@{self.host}:{self.port}"
        return self.server_url

    @property
    def basic_auth_header(self) -> str | None:
        """Возвращает значение заголовка Proxy-Authorization Basic или None."""
        if not self.has_auth or self.username is None or self.password is None:
            return None
        creds = f"{self.username}:{self.password}".encode()
        return f"Basic {base64.b64encode(creds).decode('utf-8')}"

    def to_playwright(self) -> dict[str, str]:
        """Преобразует конфигурацию в словарь параметров прокси для Playwright.

        Returns:
            Словарь с ключами server, username и password для playwright.
        """
        cfg: dict[str, str] = {"server": self.server_url}
        if self.username is not None:
            cfg["username"] = self.username
        if self.password is not None:
            cfg["password"] = self.password
        return cfg

    def to_chrome_arg(self) -> str:
        """Возвращает CLI аргумент --proxy-server для Chromium.

        Returns:
            Строка флага командной строки для запуска Chromium.
        """
        return f"--proxy-server={self.server_url}"

    def to_selenium(self) -> dict[str, str]:
        """Преобразует конфигурацию в словарь capabilities прокси для Selenium.

        Returns:
            Словарь параметров прокси для передачи в Selenium Capabilities.
        """
        host_port = f"{self.host}:{self.port}"
        return {
            "proxyType": "MANUAL",
            "httpProxy": host_port,
            "sslProxy": host_port,
        }

    def to_string(self, format: str = "url") -> str:
        """Форматирует прокси в строковое представление по заданному шаблону.

        Args:
            format: Шаблон формата ('url', 'host:port', 'host:port:user:pass', 'server').

        Returns:
            Строковое представление прокси.
        """
        match format:
            case "url":
                return self.url
            case "host:port":
                return f"{self.host}:{self.port}"
            case "host:port:user:pass":
                u = self.username or ""
                p = self.password or ""
                return f"{self.host}:{self.port}:{u}:{p}"
            case "server":
                return self.server_url
            case _:
                return self.url


class ProxyHealthResult(BaseModel):
    """Результат проверки работоспособности (Health Check) прокси-сервера."""

    is_alive: bool
    latency_ms: float = 0.0
    external_ip: str | None = None
    error: str | None = None
