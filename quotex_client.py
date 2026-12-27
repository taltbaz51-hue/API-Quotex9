"""SHIBL Quotex adapter — PRACTICE and REAL accounts."""

import os
import asyncio
import math
import inspect
import time

_client = None
_connected = False
_account_mode = None
_account_verified = False
_message = "Not connected"
_verified_balance = None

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
    global _verified_balance

    old = _client

    _client = None
    _connected = False
    _account_mode = None
    _account_verified = False
    _verified_balance = None

    if old is not None:
        try:
            await _call(old.close)
        except Exception:
            pass


async def _read_balance(client):
    balance = float(
        await asyncio.wait_for(_call(client.get_balance), timeout=25)
    )

    if not math.isfinite(balance):
        raise RuntimeError("Invalid account balance.")

    return balance


def _verify_api_mode(client, mode):
    expected = _expected_account_type(mode)

    actual = getattr(client.api, "account_type", None)

    if actual is None:
        raise RuntimeError(
            "Cannot verify active Quotex account type."
        )

    if actual != expected:
        raise RuntimeError(
            "Selected account type does not match."
        )


async def connect_account(account_type="PRACTICE"):
    global _client
    global _connected
    global _account_mode
    global _account_verified
    global _message
    global _verified_balance

    mode = normalize_mode(account_type)

    email = os.getenv("QUOTEX_EMAIL", "").strip()
    password = os.getenv("QUOTEX_PASSWORD", "")

    async with _lock:

        _connected = False
        _account_verified = False
        _account_mode = None
        _verified_balance = None

        if not email or not password:
            _message = (
                "Missing QUOTEX_EMAIL or QUOTEX_PASSWORD."
            )
            return False, _message

        try:
            from curl_cffi.requests import Response
            if not hasattr(Response, "reason_phrase"):
                Response.reason_phrase = property(lambda self: self.reason)
            from pyquotex.stable_api import Quotex

            expected = _expected_account_type(mode)

            # Reuse a live connection when possible.
            if _client is not None:
                try:
                    alive = await _call(_client.check_connect)
                except Exception:
                    alive = False

                # A live session cannot switch account type: reconnect.
                api = getattr(_client, "api", None)
                if not alive or getattr(api, "account_type", None) != expected:
                    await _discard_client()

            # Create a new client if necessary.
            if _client is None:
                _client = Quotex(
                    email=email,
                    password=password,
                    lang="en",
                    host="quotex.com",
                )

            # Set the intended account type.
            _client.account_is_demo = expected

            # Connect to Quotex.
            if not await _call(_client.check_connect):
                ok, reason = await asyncio.wait_for(
                    _call(_client.connect), timeout=60
                )

                if not ok:
                    raise RuntimeError(str(reason))

            if not _client.api:
                raise RuntimeError(
                    "Quotex API was not initialized."
                )

            # Verify the selected account, then read its balance.
            _verify_api_mode(_client, mode)
            balance = await _read_balance(_client)
            _verify_api_mode(_client, mode)

            if not await _call(_client.check_connect):
                raise RuntimeError(
                    "Connection lost during account verification."
                )

            _verified_balance = balance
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

    if not _account_verified:
        raise RuntimeError("Account is not verified.")

    if not _client.api:
        raise RuntimeError("Quotex API is unavailable.")

    _verify_api_mode(_client, _account_mode)

    async with _lock:
        if not _connected or _client is None:
            raise RuntimeError("Quotex is not connected.")
        balance = await _read_balance(_client)

    return {
        "account_mode": _account_mode,
        "balance": balance,
        "connected": True,
        "account_verified": True,
    }


async def get_assets():

    if not _connected or _client is None:
        raise RuntimeError("Quotex is not connected.")

    if not _account_verified:
        raise RuntimeError("Account is not verified.")

    methods = (
        "get_all_asset_name",
        "get_all_assets",
        "get_all_asset",
    )

    for method_name in methods:

        method = getattr(
            _client,
            method_name,
            None
        )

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


async def get_candles(symbol, period=60, limit=100):

    if not _connected or _client is None:
        raise RuntimeError("Quotex is not connected.")

    if not _account_verified:
        raise RuntimeError("Account is not verified.")

    symbol = str(symbol).strip()

    if not symbol:
        raise ValueError("Missing symbol.")

    period = int(period)

    allowed_periods = (
        5, 10, 15, 30, 60, 120,
        300, 600, 900, 1800, 3600,
    )

    if period not in allowed_periods:
        raise ValueError("Invalid candle period.")

    async with _lock:

        if not _connected or _client is None:
            raise RuntimeError("Quotex is not connected.")

        data = await asyncio.wait_for(
            _call(
                _client.get_candles,
                symbol,
                time.time(),
                period * limit,
                period,
            ),
            timeout=30,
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

    return result[-limit:]


async def place_demo_order(asset, direction, amount, duration):
    """PRACTICE only. Never retried: a retry could open a second trade."""

    async with _lock:
        if not _connected or not _account_verified or _client is None:
            raise RuntimeError("Quotex is not connected.")

        if _account_mode != "PRACTICE":
            raise RuntimeError("Orders are allowed on PRACTICE only.")

        _verify_api_mode(_client, "PRACTICE")

        ok, info = await asyncio.wait_for(
            _call(_client.buy, amount, asset, direction, duration),
            timeout=30,
        )

    return bool(ok), info


def connection_status():

    return {
        "connected": _connected,
        "source": "PyQuotex",
        "account_mode": _account_mode,
        "read_only": _account_mode != "PRACTICE",
        "account_verified": _account_verified,
        "balance": _verified_balance,
        "message": _message,
    }


async def close_client():
    global _message

    async with _lock:
        await _discard_client()
        _message = "Disconnected"
