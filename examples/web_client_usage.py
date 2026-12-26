"""Пример использования chutils.http для HTTP-запросов.

Демонстрирует:
1. Синхронный и асинхронный HTTP-клиенты (HttpClient / AsyncHttpClient).
2. Политику отказоустойчивости ResiliencePolicy (retries, timeout).
3. Ротацию User-Agent через UserAgentRotator.
4. Работу с ProxyPool (получение следующего прокси из пула).

Для работы установите extra: pip install "chutils[web]".
"""

import asyncio

from chutils.http import (
    AsyncHttpClient,
    HttpClient,
    ProxyPool,
    ResiliencePolicy,
    UserAgentRotator,
)


def run_sync_example() -> None:
    """Синхронный запрос с политикой retry и ротацией User-Agent."""
    print("=== Синхронный пример (HttpClient) ===")

    rotator = UserAgentRotator(
        user_agents=["MyCustomBrowser/1.0", "MyCustomBrowser/2.0"]
    )
    policy = ResiliencePolicy(retries=2, timeout=10.0)
    default_headers = {"User-Agent": rotator.get("round_robin")}

    with HttpClient(
        base_url="https://httpbin.org",
        default_headers=default_headers,
        policy=policy,
    ) as client:
        try:
            response = client.get("/headers")
            response.raise_for_status()
            print(f"Статус: {response.status_code}")
            print(f"Заголовки запроса: {response.json().get('headers', {})}")
        except Exception as e:
            print(f"Запрос завершился ошибкой (сеть/политика): {e}")


async def run_async_example() -> None:
    """Асинхронный запрос через AsyncHttpClient."""
    print("\n=== Асинхронный пример (AsyncHttpClient) ===")

    policy = ResiliencePolicy(retries=1, timeout=10.0)
    async with AsyncHttpClient(
        base_url="https://httpbin.org",
        policy=policy,
    ) as client:
        try:
            response = await client.get("/ip")
            response.raise_for_status()
            print(f"Успешный ответ: {response.status_code}")
        except Exception as e:
            print(f"Ошибка асинхронного запроса: {e}")


if __name__ == "__main__":
    run_sync_example()

    pool = ProxyPool(
        proxies=["http://proxy1.example:8080", "http://proxy2.example:8080"],
        strategy="round_robin",
    )
    print(f"\nProxyPool: следующий прокси — {pool.get_next()}")

    asyncio.run(run_async_example())
