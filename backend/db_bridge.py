"""
Lekki adapter bazy danych przez HTTPS (PHP PDO Bridge) dla środowisk,
w których serwer VPS (np. mikrus-frog bez dedykowanego IPv4) nie może połączyć się
bezpośrednio z portem MySQL/MariaDB na hostingu współdzielonym.

Implementuje interfejs kompatybilny z `aiomysql.Pool` (`pool.acquire()`,
`conn.cursor()`, `cur.execute()`, `cur.fetchone()`, `cur.fetchall()`, `cur.lastrowid`).
"""

from __future__ import annotations

from typing import Any

import httpx


class BridgeCursor:
    def __init__(self, pool: HttpDBPool) -> None:
        self._pool = pool
        self._rows: list[dict[str, Any]] = []
        self._idx = 0
        self.lastrowid: int = 0
        self.rowcount: int = 0

    async def __aenter__(self) -> BridgeCursor:
        return self

    async def __aexit__(self, exc_type: Any, exc: Any, tb: Any) -> None:
        return None

    async def execute(self, sql: str, params: tuple[Any, ...] | list[Any] | None = None) -> int:
        # Konwersja placeholderów %s (aiomysql) -> ? (PDO)
        pdo_sql = sql.replace("%s", "?")
        param_list = list(params) if params is not None else []

        data = await self._pool._request(pdo_sql, param_list)
        self._rows = data.get("rows", [])
        self._idx = 0
        self.lastrowid = int(data.get("lastrowid") or 0)
        self.rowcount = int(data.get("rowcount") or len(self._rows))
        return self.rowcount

    async def fetchone(self) -> dict[str, Any] | None:
        if self._idx >= len(self._rows):
            return None
        row = self._rows[self._idx]
        self._idx += 1
        return row

    async def fetchall(self) -> list[dict[str, Any]]:
        if self._idx == 0:
            self._idx = len(self._rows)
            return self._rows
        rest = self._rows[self._idx :]
        self._idx = len(self._rows)
        return rest


class BridgeConnection:
    def __init__(self, pool: HttpDBPool) -> None:
        self._pool = pool

    def cursor(self, *_args: Any, **_kwargs: Any) -> BridgeCursor:
        return BridgeCursor(self._pool)


class _AcquireContext:
    def __init__(self, pool: HttpDBPool) -> None:
        self._pool = pool

    async def __aenter__(self) -> BridgeConnection:
        return BridgeConnection(self._pool)

    async def __aexit__(self, exc_type: Any, exc: Any, tb: Any) -> None:
        return None


class HttpDBPool:
    """Asynchroniczna pula połączeń realizowana przez HTTPS PDO Bridge."""

    def __init__(self, bridge_url: str, bridge_token: str) -> None:
        self._url = bridge_url
        self._client = httpx.AsyncClient(
            timeout=httpx.Timeout(20.0, connect=5.0),
            headers={
                "X-Bridge-Token": bridge_token,
                "Content-Type": "application/json",
            },
        )

    def acquire(self) -> _AcquireContext:
        return _AcquireContext(self)

    async def _request(self, sql: str, params: list[Any]) -> dict[str, Any]:
        resp = await self._client.post(self._url, json={"sql": sql, "params": params})
        resp.raise_for_status()
        payload = resp.json()
        if not payload.get("ok"):
            raise RuntimeError(payload.get("error") or "Unknown DB bridge error")
        return payload

    def close(self) -> None:
        pass

    async def wait_closed(self) -> None:
        await self._client.aclose()
