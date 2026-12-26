"""Network adapters of the financial planning (stage FIN): GENESIS-Online (consumer price index) and Open Food Facts Prices.

Both run on Home Assistant's shared aiohttp session (never blocking the event loop) and send exactly one request per call;
nothing is retried. The parsing is pure and lives in the core (``core/price_index.py``, ``core/price_sources.py``).

GENESIS (documentation "GENESIS-Webservices Einfuehrung", version 5.1 of 01.06.2026): every request except ``whoami``
needs credentials; the personal token goes into the HTTP header field ``username`` (no password with a token); the other
parameters are a form body (``application/x-www-form-urlencoded``) of a POST to ``.../genesisWS/rest/2020/data/table``.
The answer is JSON with ``Status`` (``Code`` 0 = success) and ``Object.Content`` (the table as "datencsv" text). A refusal
(HTTP 401/403, or a status naming the login) stops the requests until the options are saved again (the entry reloads).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

import aiohttp

from homeassistant.core import HomeAssistant
from homeassistant.helpers.aiohttp_client import async_get_clientsession

from ..core.finance_defaults import FETCH_TIMEOUT_S, OFF_PAGE_SIZE

GENESIS_URL = "https://genesis.destatis.de/genesisWS/rest/2020/data/table"
OFF_URL = "https://prices.openfoodfacts.org/api/v1/prices"
USER_AGENT = "HydroponicsManager (Home Assistant integration; https://github.com/Coernel82/hydroponics-manager-for-homeassistant)"
_HTTP_UNAUTHORIZED = (401, 403)
_LOGIN_WORDS = ("anmeld", "login", "passwort", "password", "kennung", "token", "berechtigung")


class FetchError(Exception):
    """A request that did not give data: ``reason`` is ``refused``, ``http``, ``network``, ``status`` or ``answer``."""

    def __init__(self, reason: str, detail: str = "") -> None:
        super().__init__(f"{reason}: {detail}" if detail else reason)
        self.reason = reason
        self.detail = detail


@dataclass(slots=True)
class GenesisState:
    """Per entry: whether GENESIS refused the token (then nothing is sent until the options are saved) and the last result."""

    refused: bool = False
    last_error: str | None = None
    last_fetch: str | None = None
    requests: int = 0
    log: list[str] = field(default_factory=list)


async def async_fetch_genesis(hass: HomeAssistant, state: GenesisState, token: str, table: str, start_year: int, end_year: int) -> str:
    """One ``data/table`` request; returns ``Object.Content``. Raises ``FetchError``; a refusal sets ``state.refused``."""
    if state.refused:
        raise FetchError("refused", "the token was refused before; save the options again")
    session = async_get_clientsession(hass)
    body = {
        "name": table, "area": "all", "compress": "false", "transpose": "false", "startyear": str(start_year), "endyear": str(end_year),
        "job": "false", "language": "de",
    }  # fmt: skip
    headers = {"username": token, "User-Agent": USER_AGENT, "Content-Type": "application/x-www-form-urlencoded"}
    state.requests += 1
    try:
        async with session.post(GENESIS_URL, data=body, headers=headers, timeout=aiohttp.ClientTimeout(total=FETCH_TIMEOUT_S)) as response:
            if response.status in _HTTP_UNAUTHORIZED:
                state.refused = True
                raise FetchError("refused", f"HTTP {response.status}")
            if response.status != 200:  # noqa: PLR2004
                raise FetchError("http", f"HTTP {response.status}")
            answer: Any = await response.json(content_type=None)
    except (aiohttp.ClientError, TimeoutError, ValueError) as err:
        raise FetchError("network", str(err) or type(err).__name__) from err
    status = answer.get("Status") if isinstance(answer, dict) else None
    code = status.get("Code") if isinstance(status, dict) else None
    if code not in (0, "0"):
        text = str(status.get("Content", "")) if isinstance(status, dict) else ""
        if any(word in text.casefold() for word in _LOGIN_WORDS):
            state.refused = True
            raise FetchError("refused", text)
        raise FetchError("status", f"{code}: {text}")
    content = (answer.get("Object") or {}).get("Content") if isinstance(answer, dict) else None
    if not isinstance(content, str):
        raise FetchError("answer", "no Object.Content")
    return content


async def async_fetch_off(hass: HomeAssistant, category_tag: str) -> dict[str, Any]:
    """One request for the newest Open Food Facts price reports of a category in euro (one page)."""
    session = async_get_clientsession(hass)
    params = {"category_tag": category_tag, "currency": "EUR", "size": str(OFF_PAGE_SIZE), "order_by": "-date"}
    try:
        async with session.get(OFF_URL, params=params, headers={"User-Agent": USER_AGENT}, timeout=aiohttp.ClientTimeout(total=FETCH_TIMEOUT_S)) as response:
            if response.status in _HTTP_UNAUTHORIZED:
                raise FetchError("refused", f"HTTP {response.status}")
            if response.status != 200:  # noqa: PLR2004
                raise FetchError("http", f"HTTP {response.status}")
            answer = await response.json(content_type=None)
    except (aiohttp.ClientError, TimeoutError, ValueError) as err:
        raise FetchError("network", str(err) or type(err).__name__) from err
    if not isinstance(answer, dict):
        raise FetchError("answer", "not an object")
    return answer
