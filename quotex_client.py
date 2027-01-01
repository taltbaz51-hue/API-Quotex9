"""SHIBL browser-first Quotex adapter.

Server-side Quotex credentials and PyQuotex login are disabled.
Market/account data must come through a separately authenticated,
authorized browser bridge. No data is fabricated here.
"""

_message = (
    "Quotex browser bridge is not paired. "
    "Server-side login is disabled."
)


def normalize_mode(mode: str) -> str:
    value = str(mode).strip().upper()
    if value in ("DEMO", "PRACTICE"):
        return "PRACTICE"
    if value in ("REAL", "LIVE"):
        return "REAL"
    raise ValueError("Account type must be PRACTICE or REAL")


def normalize_symbol(symbol: str) -> str:
    value = str(symbol or "").strip().upper()
    is_otc = value.endswith(" OTC") or value.endswith("_OTC")

    if is_otc:
        value = value[:-4].strip()

    value = value.replace("/", "").replace(" ", "")
    prefix = "#" if value.startswith("#") else ""
    body = value[1:] if prefix else value
    if not body or not body.isalnum():
        raise ValueError("Invalid market symbol.")
    return prefix + body + ("_otc" if is_otc else "")


# ---- PyQuotex bridge: one isolated worker process per SHIBL user ----
import asyncio, json, os, shutil, sys, time
from pathlib import Path

CLOCK_SKEW = 2  # seconds SHIBL's clock is moved ahead, as tuned by the owner
_sessions: dict[int, "_Session"] = {}
_locks: dict[int, asyncio.Lock] = {}


def bridge_enabled() -> bool:
    return os.getenv("SHIBL_QUOTEX_MODE", "").strip().lower() == "pyquotex"


def real_allowed() -> bool:
    return os.getenv("SHIBL_ALLOW_REAL", "").strip().lower() == "true"


def _home(user_id: int) -> Path:
    return Path(os.getenv("SHIBL_DATA_DIR", "./data")).resolve() / "quotex" / str(int(user_id))


class _Session:
    def __init__(self):
        self.proc = self.reader = self.login = self.mode = None
        self.pending, self.seq, self.connected = {}, 0, False
        self.need_pin = asyncio.Event()
        self.streams = set()
        self.last_used = time.time()

    async def start(self, user_id):
        home = _home(user_id)
        home.mkdir(parents=True, exist_ok=True)
        secret = ("SHIBL_ADMIN_KEY", "SHIBL_OWNER_PIN", "SHIBL_BRIDGE_KEY", "QUOTEX_EMAIL", "QUOTEX_PASSWORD")
        env = {k: v for k, v in os.environ.items() if k not in secret}
        env["PYTHONPATH"] = os.pathsep.join(p for p in sys.path if p)
        self.proc = await asyncio.create_subprocess_exec(
            sys.executable, str(Path(__file__).with_name("quotex_worker.py").resolve()),
            cwd=home, env=env, limit=2 ** 24,
            stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE)
        self.reader = asyncio.create_task(self.read())

    async def read(self):
        try:
            while line := await self.proc.stdout.readline():
                msg = json.loads(line)
                if msg.get("need_pin"):
                    self.need_pin.set()
                    continue
                future = self.pending.pop(msg["id"], None)
                if future and not future.done():
                    if msg["ok"]:
                        future.set_result(msg["result"])
                    else:
                        future.set_exception(RuntimeError(msg["error"]))
        finally:
            self.connected = False
            for future in self.pending.values():
                if not future.done():
                    future.set_exception(RuntimeError("انقطع اتصال Quotex"))
            self.pending.clear()

    def send(self, msg):
        self.proc.stdin.write((json.dumps(msg) + "\n").encode())

    def request(self, method, *args):
        self.seq += 1
        future = self.pending[self.seq] = asyncio.get_running_loop().create_future()
        self.send({"id": self.seq, "method": method, "args": args})
        return future

    async def stop(self):
        self.connected = False
        if self.proc and self.proc.returncode is None:
            self.proc.kill()
            await self.proc.wait()


async def _call(user_id, method, *args, timeout=45):
    session = _sessions.get(user_id)
    if not session or not session.connected:
        raise RuntimeError("Quotex غير متصل؛ سجّل دخول حسابك من نافذة شبل")
    return await asyncio.wait_for(session.request(method, *args), timeout)


def touch(user_id: int):
    if user_id in _sessions:
        _sessions[user_id].last_used = time.time()


def idle_users(seconds: float) -> list:
    return [u for u, s in _sessions.items() if time.time() - s.last_used > seconds]


async def _finish_login(user_id, session):
    """Wait until the login succeeds, fails, or Quotex asks for the 2FA code."""
    waiter = asyncio.create_task(session.need_pin.wait())
    done, _ = await asyncio.wait({session.login, waiter}, timeout=180, return_when=asyncio.FIRST_COMPLETED)
    waiter.cancel()
    if session.login not in done:
        if session.need_pin.is_set():
            return False, "PIN_REQUIRED"
        await close_client(user_id)
        return False, "انتهت مهلة دخول Quotex"
    try:
        session.login.result()
        await asyncio.wait_for(session.request("change_account", session.mode), 45)
    except Exception as exc:
        await close_client(user_id)
        return False, str(exc)
    session.connected = True
    return True, f"متصل بـ Quotex ({session.mode})"


async def connect_account(user_id: int, account_type="PRACTICE", email=None, password=None):
    mode = normalize_mode(account_type)
    if not bridge_enabled():
        return False, _message
    if mode == "REAL" and not real_allowed():
        return False, "REAL مقفول"
    async with _locks.setdefault(user_id, asyncio.Lock()):
        session = _sessions.get(user_id)
        if session and session.connected and not email:
            try:
                await _call(user_id, "change_account", mode)
            except Exception as exc:
                return False, str(exc)
            session.mode = mode
            return True, f"متصل بـ Quotex ({mode})"
        if not email or not password:
            return False, "سجّل دخول Quotex من نافذة شبل"
        await close_client(user_id)
        if len(_sessions) >= int(os.getenv("SHIBL_MAX_SESSIONS", "3")):
            return False, "السيرفر ممتلئ حالياً؛ حاول لاحقاً"
        session = _sessions[user_id] = _Session()
        session.mode = mode
        try:
            await session.start(user_id)
            session.login = session.request("connect", email, password)
        except Exception as exc:
            await close_client(user_id)
            return False, f"تعذر تشغيل الجسر: {type(exc).__name__}"
        return await _finish_login(user_id, session)


async def submit_pin(user_id: int, pin: str):
    async with _locks.setdefault(user_id, asyncio.Lock()):
        session = _sessions.get(user_id)
        if not session or not session.need_pin.is_set():
            return False, "لا يوجد رمز تحقق مطلوب"
        session.need_pin.clear()
        session.send({"pin": str(pin).strip()})
        return await _finish_login(user_id, session)


async def close_client(user_id: int):
    session = _sessions.pop(user_id, None)
    if session:
        await session.stop()


async def forget_user(user_id: int):
    """Logout or revoke: stop the worker and delete its stored Quotex session."""
    await close_client(user_id)
    shutil.rmtree(_home(user_id), ignore_errors=True)


async def close_all():
    for user_id in list(_sessions):
        await close_client(user_id)


def connection_status(user_id: int):
    session = _sessions.get(user_id)
    on = bool(session and session.connected)
    if not bridge_enabled():
        return {"connected": False, "source": "browser_bridge", "account_mode": None,
                "read_only": True, "account_verified": False, "message": _message}
    return {"connected": on, "source": "pyquotex", "account_mode": session.mode if on else None,
            "read_only": False, "account_verified": on,
            "message": "متصل" if on else "حساب Quotex غير متصل"}


async def get_account(user_id: int):
    balance = await _call(user_id, "get_balance")
    return {"balance": balance, "account_mode": _sessions[user_id].mode}


def _payout(row):
    """Profit percent from the platform's instrument row (1 minute, else general), or None."""
    for index in (-8, 5):
        try:
            value = float(row[index])
        except (IndexError, KeyError, TypeError, ValueError):
            continue
        if 0 < value <= 100:
            return int(value)
    return None

async def live_candle(user_id: int, symbol, period):
    """Forming candle built from the platform's real-time ticks, or None if unavailable."""
    pair, period = normalize_symbol(symbol), int(period)
    try:
        session = _sessions[user_id]
        if pair not in session.streams:
            await _call(user_id, "start_candles_stream", pair, period, timeout=5)
            session.streams.add(pair)
        ticks = await _call(user_id, "get_realtime_price", pair, timeout=3) or []
        last = float(ticks[-1]["time"])
        prices = [float(t["price"]) for t in ticks if float(t["time"]) >= last // period * period]
        return {"open": prices[0], "high": max(prices), "low": min(prices), "close": prices[-1]}
    except Exception:
        return None


async def get_assets(user_id: int, market="STANDARD"):
    category = str(market).strip().upper()
    if category not in ("STANDARD", "OTC"):
        raise ValueError("Market must be STANDARD or OTC.")
    await _call(user_id, "get_all_assets")
    out = []
    for row in await _call(user_id, "get_all_asset_name") or []:
        code, name = row[0], row[-1]
        if code.lower().endswith("_otc") != (category == "OTC"):
            continue
        row, info = await _call(user_id, "check_asset_open", code)
        out.append({"symbol": code, "name": name, "is_open": bool(info and info[-1]), "payout": _payout(row)})
    return sorted(out, key=lambda a: not a["is_open"])


async def get_candles(user_id: int, symbol, period=60):
    pair, period = normalize_symbol(symbol), int(period)
    rows = await _call(user_id, "get_candles", pair, time.time(), period * 200, period)
    if len(rows or []) < 40:  # recent call returns too few candles for Waker
        older = await _call(user_id, "get_historical_candles", pair, period * 200, period, 2, timeout=90)
        rows = list(older or []) + list(rows or [])
    out = {}
    for r in rows or []:
        try:
            t = int(r["time"])
            out[t] = {"time": t, "open": float(r["open"]), "close": float(r["close"]),
                      "high": float(r.get("high", r.get("max"))), "low": float(r.get("low", r.get("min")))}
        except (KeyError, TypeError, ValueError):
            continue
    return [out[t] for t in sorted(out)]


async def switch_asset(user_id: int, symbol, period=60):
    return await get_candles(user_id, symbol, period)


async def place_order(user_id: int, symbol, direction, amount, duration):
    if not bridge_enabled():
        raise RuntimeError("Quotex bridge is disabled.")
    side = str(direction).strip().lower()
    amount, duration = float(amount), int(duration)
    if side not in ("call", "put") or not 1 <= amount <= 1000 or not 5 <= duration <= 3600:
        raise ValueError("طلب صفقة غير صالح")
    if connection_status(user_id)["account_mode"] == "REAL" and not real_allowed():
        raise ValueError("REAL مقفول")
    pair = normalize_symbol(symbol)
    print("BUY: user", user_id, pair, side, duration, flush=True)
    ok, info = await _call(user_id, "buy", amount, pair, side, duration)
    if not ok:
        raise RuntimeError(f"رفض Quotex الصفقة: {info}")
    return info


async def check_result(user_id: int, order_info, timeout=None):
    res = await _call(user_id, "check_win", order_info["id"], timeout=timeout or 180)
    if isinstance(res, (tuple, list)):
        outcome, profit = str(res[0]).lower(), float(res[1] or 0)
    else:
        outcome, profit = ("win" if res else "loss"), float(await _call(user_id, "get_profit") or 0)
    if outcome == "loss":
        return -(abs(profit) or float(order_info.get("amount") or 0))
    return profit


async def platform_time(user_id: int):
    """Quotex server clock (epoch seconds), or None."""
    try:
        value = float(await _call(user_id, "server_time", timeout=5))
    except Exception:
        return None
    offset = value - time.time()
    if abs(offset) >= 86400:
        return None
    return time.time() + offset - round(offset / 900) * 900 + CLOCK_SKEW
