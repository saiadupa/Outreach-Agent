"""Shared HTTP client + politeness controls."""
from __future__ import annotations

import asyncio
from collections.abc import Mapping
from typing import Any

import httpx
from aiolimiter import AsyncLimiter
from tenacity import (
    retry,
    retry_if_exception_type,
    stop_after_attempt,
    wait_exponential,
)

from outreach_agent.config import settings
from outreach_agent.util.logging import get_logger

log = get_logger("http")

# Per-host rate limiter: max 4 req/sec/host
_LIMITERS: dict[str, AsyncLimiter] = {}


def _limiter_for(host: str) -> AsyncLimiter:
    if host not in _LIMITERS:
        _LIMITERS[host] = AsyncLimiter(max_rate=4, time_period=1)
    return _LIMITERS[host]


def default_headers() -> dict[str, str]:
    return {
        "User-Agent": settings.user_agent,
        "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
        "Accept-Language": "en-US,en;q=0.5",
    }


class HttpClient:
    """Thin async wrapper around httpx with politeness + retry."""

    def __init__(self, timeout: float = 20.0) -> None:
        self._client = httpx.AsyncClient(
            timeout=timeout,
            follow_redirects=True,
            headers=default_headers(),
            verify=True,
        )

    async def __aenter__(self) -> HttpClient:
        return self

    async def __aexit__(self, *exc: Any) -> None:
        await self._client.aclose()

    @retry(
        stop=stop_after_attempt(3),
        wait=wait_exponential(multiplier=1, min=1, max=10),
        retry=retry_if_exception_type((httpx.TransportError, httpx.RemoteProtocolError)),
        reraise=True,
    )
    async def get(
        self,
        url: str,
        *,
        headers: Mapping[str, str] | None = None,
        params: Mapping[str, Any] | None = None,
    ) -> httpx.Response:
        host = httpx.URL(url).host
        async with _limiter_for(host):
            return await self._client.get(url, headers=dict(headers or {}), params=dict(params or {}))

    @retry(
        stop=stop_after_attempt(3),
        wait=wait_exponential(multiplier=1, min=1, max=10),
        retry=retry_if_exception_type((httpx.TransportError, httpx.RemoteProtocolError)),
        reraise=True,
    )
    async def post(
        self,
        url: str,
        *,
        json: Any | None = None,
        data: Any | None = None,
        headers: Mapping[str, str] | None = None,
    ) -> httpx.Response:
        host = httpx.URL(url).host
        async with _limiter_for(host):
            return await self._client.post(
                url, json=json, data=data, headers=dict(headers or {})
            )


def run_sync(coro):
    """Run an async coroutine from sync code, creating a loop if needed."""
    try:
        loop = asyncio.get_running_loop()
    except RuntimeError:
        return asyncio.run(coro)
    return loop.run_until_complete(coro)
