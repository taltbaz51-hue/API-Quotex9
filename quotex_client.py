
"""SHIBL Quotex adapter — DEMO and REAL account connection."""
import os
import asyncio

_client = None
_connected = False
_account_mode = None
_message = "Not connected"
_lock = asyncio.Lock()


def normalize_mode(mode):
    mode = str(mode).strip().upper()

    if mode in ("DEMO", "PRACTICE"):
        return "PRACTICE"

    if mode in ("REAL", "LIVE"):
        return "REAL"

    raise ValueError("Account type must be PRACTICE or REAL")


async def connect_account(account_type="PRACTICE"):
    global _client, _connected, _account_mode, _message

    mode = normalize_mode(account_type)

    email = os.getenv("QUOTEX_EMAIL", "").strip()
    password = os.getenv("QUOTEX_PASSWORD", "")

    if not email or not password:
        _message = "Missing Quotex credentials."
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

            if not await _client.check_connect():
                _client.account_is_demo = (
                    AccountType.DEMO if mode == "PRACTICE"
                    else AccountType.REAL
                )

                ok, reason = await _client.connect()

                if not ok:
                    _connected = False
                    _message = str(reason)
                    return False, _message

            expected_type = (
    AccountType.DEMO if mode == "PRACTICE"
    else AccountType.REAL
)

# اطلب تبديل الحساب وانتظر وصول بيانات الرصيد الجديدة
_client.api.account_balance = None
await _client.change_account(mode)

balance = await _client.get_balance(timeout=15)

if _client.api.account_type != expected_type:
    raise RuntimeError("Selected account type does not match.")

if _client.api.account_balance is None:
    raise RuntimeError("Fresh account balance was not received.")

balance_key = "demoBalance" if mode == "PRACTICE" else "liveBalance"

if balance_key not in _client.api.account_balance:
    raise RuntimeError("Selected account balance is not available.")

            _connected = True
            _account_mode = mode
            _message = "Connected. Account balance retrieved."

            return True, _message

    except Exception as exc:
        _connected = False
        _message = f"{type(exc).__name__}: {exc}"
        return False, _message


async def get_account():
    if not _connected or _client is None:
        raise RuntimeError("Quotex is not connected.")

    balance = await _client.get_balance()

    return {
        "account_mode": _account_mode,
        "balance": balance,
        "connected": True,
    }


async def get_candles(symbol: str, period: int = 60):
    if not _connected or _client is None:
        raise RuntimeError("Quotex is not connected.")

    symbol = symbol.strip().upper()

    if not symbol:
        raise ValueError("Missing symbol.")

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
            for key in ("time", "open", "high", "low", "close", "volume")
            if candle.get(key) is not None
        }

        if item:
            result.append(item)

    return result[-500:]


def connection_status():
    return {
        "connected": _connected,
        "source": "PyQuotex",
        "account_mode": _account_mode,
        "read_only": True,
        "message": _message,
    }


async def close_client():
    global _client, _connected, _account_mode, _message

    async with _lock:
        if _client is not None:
            await _client.close()

        _client = None
        _connected = False
        _account_mode = None
        _message = "Disconnected"
