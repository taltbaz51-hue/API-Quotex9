
"""SHIBL Quotex adapter — PRACTICE and REAL account connection.

Uses the unofficial PyQuotex library.
Connection and market-data adapter only; no order execution.
"""

import os
import asyncio
from typing import Any

_client = None
_connected = False
_account_mode = None
_message = "Not connected"

_lock = asyncio.Lock()


def normalize_mode(mode: str) -> str:
    """Normalize the requested account mode."""
    value = str(mode).strip().upper()

    if value in ("DEMO", "PRACTICE"):
        return "PRACTICE"

    if value in ("REAL", "LIVE"):
        return "REAL"

    raise ValueError("Account type must be PRACTICE or REAL")


async def connect_account(account_type: str = "PRACTICE"):
    """Connect to Quotex and require a fresh balance payload."""
    global _client, _connected, _account_mode, _message

    mode = normalize_mode(account_type)

    email = os.getenv("QUOTEX_EMAIL", "").strip()
    password = os.getenv("QUOTEX_PASSWORD", "")

    if not email or not password:
        _connected = False
        _message = "Missing QUOTEX_EMAIL or QUOTEX_PASSWORD."
        return False, _message

    try:
        from pyquotex.stable_api import Quotex
        from pyquotex.utils.account_type import AccountType

        async with _lock:
            if _client is None:
                _client = Quotex(
                    email=email,
                    password=password,
                    lang="en",
                    host="quotex.com",
                )

            expected_type = (
                AccountType.DEMO
                if mode == "PRACTICE"
                else AccountType.REAL
            )

            # Select the requested account before connecting.
            _client.account_is_demo = expected_type

            if not await _client.check_connect():
                ok, reason = await _client.connect()

                if not ok:
                    _connected = False
                    _message = str(reason)
                    return False, _message

            # Clear the old balance so stale data cannot pass validation.
            _client.api.account_balance = None

            # PyQuotex expects the string PRACTICE or REAL here.
            await _client.change_account(mode)

            # Wait for a fresh balance payload from the connection.
            await _client.get_balance(timeout=15)

            balance_data = _client.api.account_balance

            if balance_data is None:
                raise RuntimeError(
                    "Fresh account balance was not received."
                )

            # This checks the library's selected mode, not an
            # independent broker-side confirmation.
            if _client.api.account_type != expected_type:
                raise RuntimeError(
                    "Selected account type does not match."
                )

            balance_key = (
                "demoBalance"
                if mode == "PRACTICE"
                else "liveBalance"
            )

            if balance_key not in balance_data:
                raise RuntimeError(
                    f"{mode} account balance is not available."
                )

            _connected = True
            _account_mode = mode
            _message = (
                f"Connected to {mode}. Fresh balance received."
            )

            return True, _message

    except Exception as exc:
        _connected = False
        _message = f"{type(exc).__name__}: {exc}"
        return False, _message


async def get_account():
    """Return the selected account mode and current balance."""
    if not _connected or _client is None:
        raise RuntimeError("Quotex is not connected.")

    balance_data = _client.api.account_balance

    if not isinstance(balance_data, dict):
        raise RuntimeError("Account balance data is unavailable.")

    balance_key = (
        "demoBalance"
        if _account_mode == "PRACTICE"
        else "liveBalance"
    )

    if balance_key not in balance_data:
        raise RuntimeError("Selected account balance is unavailable.")

    return {
        "account_mode": _account_mode,
        "balance": balance_data[balance_key],
        "connected": True,
        "account_verified": False,
    }


async def get_candles(
    symbol: str,
    period: int = 60,
):
    """Fetch recent market candles."""
    if not _connected or _client is None:
        raise RuntimeError("Quotex is not connected.")

    symbol = str(symbol).strip().upper()

    if not symbol:
        raise ValueError("Missing symbol.")

    if period not in (
        5, 10, 15, 30, 60, 120, 300, 600,
        900, 1800, 3600,
    ):
        raise ValueError("Invalid candle period.")

    async with _lock:
        await _client.start_candles_stream(symbol, period)
        data = await _client.get_realtime_candles(symbol, period)

    if not data:
        return []

    if isinstance(data, dict):
        data = list(data.values())

    result = []

    for candle in data:
        if not isinstance(candle, dict):
            continue

        item = {
            key: candle[key]
            for key in (
                "time",
                "open",
                "high",
                "low",
                "close",
                "volume",
            )
            if candle.get(key) is not None
        }

        if item:
            result.append(item)

    return result[-500:]


def connection_status():
    """Return current adapter connection status."""
    return {
        "connected": _connected,
        "source": "PyQuotex",
        "account_mode": _account_mode,
        "read_only": True,
        "account_verified": False,
        "message": _message,
    }


async def close_client():
    """Close the Quotex connection and reset adapter state."""
    global _client, _connected, _account_mode, _message

    async with _lock:
        if _client is not None:
            await _client.close()

        _client = None
        _connected = False
        _account_mode = None
        _message = "Disconnected"
