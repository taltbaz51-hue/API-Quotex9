
"""SHIBL Quotex adapter — PRACTICE and REAL accounts."""

import os
import asyncio
import math
import inspect

_client = None
_connected = False
_account_mode = None
_account_verified = False
_message = "Not connected"

_lock = asyncio.Lock()


def normalize_mode(mode: str) -> str:
    value = str(mode).strip().upper()

    if value in ("DEMO", "PRACTICE"):
        return "PRACTICE"

    if value in ("REAL", "LIVE"):
        return "REAL"

    raise ValueError("Account type must be PRACTICE or REAL")


def _expected_account_type(mode):
    from pyquotex.utils.account_type import AccountType

    return (
        AccountType.DEMO
        if mode == "PRACTICE"
        else AccountType.REAL
    )


async def _call(method, *args, **kwargs):
    result = method(*args, **kwargs)

    if inspect.isawaitable(result):
        return await result

    return result


async def _discard_client():
    global _client
    global _connected
    global _account_mode
    global _account_verified

    old = _client

    _client = None
    _connected = False
    _account_mode = None
    _account_verified = False

    if old is not None:
        try:
            await old.close()
        except Exception:
            pass


async def connect_account(account_type="PRACTICE"):
    global _client
    global _connected
    global _account_mode
    global _account_verified
    global _message

    mode = normalize_mode(account_type)

    email = os.getenv("QUOTEX_EMAIL", "").strip()
    password = os.getenv("QUOTEX_PASSWORD", "")

    async with _lock:

        _connected = False
        _account_verified = False
        _account_mode = None

        if not email or not password:
            _message = "Missing QUOTEX_EMAIL or QUOTEX_PASSWORD."
            return False, _message

        try:
            from pyquotex.stable_api import Quotex

            expected = _expected_account_type(mode)

            if _client is not None:

                try:
                    alive = await _client.check_connect()
                except Exception:
                    alive = False

                if not alive:
                    await _discard_client()

            if _client is None:
                _client = Quotex(
                    email=email,
                    password=password,
                    lang="en",
                    host="quotex.com",
                )

            _client.account_is_demo = expected

            if not await _client.check_connect():

                ok, reason = await _client.connect()

                if not ok:
                    raise RuntimeError(str(reason))

            if not _client.api:
                raise RuntimeError("Quotex API was not initialized.")

            await _client.change_account(mode)

            if _client.api.account_type != expected:
                raise RuntimeError("Account mode mismatch.")

            _client.api.account_balance = None

            await _client.get_balance(timeout=20)

            balance_data = _client.api.account_balance

            if not isinstance(balance_data, dict):
                raise RuntimeError("Fresh account balance unavailable.")

            balance_key = (
                "demoBalance"
                if mode == "PRACTICE"
                else "liveBalance"
            )

            if balance_key not in balance_data:
                raise RuntimeError(
                    f"{mode} account balance unavailable."
                )

            balance = float(balance_data[balance_key])

            if not math.isfinite(balance):
                raise RuntimeError("Invalid account balance.")

            if _client.api.account_type != expected:
                raise RuntimeError("Selected account type does not match.")

            _connected = True
            _account_mode = mode
            _account_verified = True

            _message = (
                f"Connected to {mode}. "
                "Account mode and fresh balance verified."
            )

            return True, _message

        except Exception as exc:

            error = f"{type(exc).__name__}: {exc}"

            await _discard_client()

            _message = error

            return False, error


async def get_account():

    if not _connected or _client is None:
        raise RuntimeError("Quotex is not connected.")

    if not _client.api:
        raise RuntimeError("Quotex API is unavailable.")

    expected = _expected_account_type(_account_mode)

    if _client.api.account_type != expected:
        raise RuntimeError("Account mode mismatch.")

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

    balance = float(balance_data[balance_key])

    if not math.isfinite(balance):
        raise RuntimeError("Invalid account balance.")

    return {
        "account_mode": _account_mode,
        "balance": balance,
        "connected": True,
        "account_verified": _account_verified,
    }


async def get_assets():

    if not _connected or _client is None:
        raise RuntimeError("Quotex is not connected.")

    methods = (
        "get_all_asset_name",
        "get_all_assets",
        "get_all_asset",
    )

    for method_name in methods:

        method = getattr(_client, method_name, None)

        if not callable(method):
            continue

        result = await _call(method)

        if isinstance(result, dict):
            assets = list(result.keys())

        elif isinstance(result, (list, tuple, set)):
            assets = list(result)

        else:
            continue

        cleaned = []

        for asset in assets:
            if isinstance(asset, str) and asset.strip():
                cleaned.append(asset.strip())

            elif isinstance(asset, (list, tuple)) and asset:
                if isinstance(asset[0], str):
                    cleaned.append(asset[0].strip())

        if cleaned:
            return sorted(set(cleaned))

    raise RuntimeError(
        "This installed PyQuotex version does not expose "
        "a supported asset-list method."
    )


async def get_candles(symbol, period=60):

    if not _connected or _client is None:
        raise RuntimeError("Quotex is not connected.")

    symbol = str(symbol).strip()

    if not symbol:
        raise ValueError("Missing symbol.")

    if period not in (
        5, 10, 15, 30, 60, 120,
        300, 600, 900, 1800, 3600,
    ):
        raise ValueError("Invalid candle period.")

    async with _lock:

        await _client.start_candles_stream(
            symbol,
            period
        )

        data = await _client.get_realtime_candles(
            symbol,
            period
        )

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

    result.sort(
        key=lambda item: item.get("time", 0)
    )

    return result[-500:]


def connection_status():

    return {
        "connected": _connected,
        "source": "PyQuotex",
        "account_mode": _account_mode,
        "read_only": True,
        "account_verified": _account_verified,
        "message": _message,
    }


async def close_client():
    global _message

    async with _lock:
        await _discard_client()
        _message = "Disconnected"
