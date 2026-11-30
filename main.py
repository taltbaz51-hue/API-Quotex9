
import asyncio
import hashlib
import math
import os
import re
import secrets
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional

from fastapi import FastAPI, Header, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel, EmailStr, Field, ConfigDict

from pyquotex.stable_api import Quotex


# ==========================================
# SHIBL CONFIGURATION
# ==========================================

APP_NAME = "SHIBL"
APP_VERSION = "2.0.0"

SESSION_TTL = int(os.getenv("SESSION_TTL", "43200"))
MAX_STAKE = float(os.getenv("MAX_STAKE", "5"))
MIN_STAKE = float(os.getenv("MIN_STAKE", "1"))

CONNECT_TIMEOUT = 45
SESSION_ROOT = Path(
    os.getenv("SESSION_ROOT", "/tmp/shibl_sessions")
)

SESSION_ROOT.mkdir(parents=True, exist_ok=True)

if not math.isfinite(MIN_STAKE) or not math.isfinite(MAX_STAKE):
    raise RuntimeError("Invalid stake configuration")

if MIN_STAKE <= 0 or MAX_STAKE < MIN_STAKE:
    raise RuntimeError("Invalid MIN_STAKE or MAX_STAKE")


# ==========================================
# APPLICATION
# ==========================================

app = FastAPI(
    title="SHIBL API",
    version=APP_VERSION,
    description="SHIBL Quotex DEMO-only server",
)

origins = [
    item.strip()
    for item in os.getenv("CORS_ORIGINS", "").split(",")
    if item.strip()
]

app.add_middleware(
    CORSMiddleware,
    allow_origins=origins or [],
    allow_credentials=bool(origins),
    allow_methods=["GET", "POST"],
    allow_headers=["Authorization", "Content-Type"],
)


# ==========================================
# SESSION MANAGEMENT
# ==========================================

@dataclass
class UserSession:
    token: str
    client: object
    mode: str = "DEMO"
    created_at: float = field(default_factory=time.time)
    last_seen: float = field(default_factory=time.time)
    lock: asyncio.Lock = field(default_factory=asyncio.Lock)


sessions: dict[str, UserSession] = {}
sessions_lock = asyncio.Lock()
cleanup_task = None


# ==========================================
# REQUEST MODELS
# ==========================================

class LoginRequest(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)

    email: EmailStr
    password: str = Field(min_length=1, max_length=256)


class TradeRequest(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)

    asset: str = Field(min_length=3, max_length=30)
    direction: str = Field(min_length=3, max_length=4)
    amount: float = Field(gt=0, allow_inf_nan=False)
    duration: int = Field(gt=0, le=3600)


# ==========================================
# SECURITY HELPERS
# ==========================================

def safe_error(exc: Exception) -> str:
    name = type(exc).__name__

    if name in {
        "TimeoutError",
        "ConnectionError",
        "ConnectError",
        "ReadTimeout",
    }:
        return "تعذر الاتصال بالمنصة. حاول مرة أخرى."

    return "فشل تنفيذ الطلب. تحقق من الاتصال والإعدادات."


def get_token(authorization: Optional[str]) -> str:
    if not authorization:
        raise HTTPException(401, "يلزم تسجيل الدخول")

    scheme, separator, token = authorization.partition(" ")

    if (
        not separator
        or scheme.lower() != "bearer"
        or not token.strip()
    ):
        raise HTTPException(401, "رمز الجلسة غير صالح")

    return token.strip()


async def close_client(client):
    if client is not None:
        try:
            await client.close()
        except Exception:
            pass


async def close_session(token: str):
    async with sessions_lock:
        session = sessions.pop(token, None)

    if session:
        await close_client(session.client)


async def get_session(
    authorization: Optional[str],
) -> UserSession:

    token = get_token(authorization)
    expired = None

    async with sessions_lock:
        session = sessions.get(token)

        if not session:
            raise HTTPException(
                401,
                "الجلسة غير موجودة أو انتهت"
            )

        if time.time() - session.last_seen > SESSION_TTL:
            expired = sessions.pop(token, None)
        else:
            session.last_seen = time.time()
            return session

    if expired:
        await close_client(expired.client)

    raise HTTPException(
        401,
        "انتهت الجلسة، سجل الدخول مجدداً"
    )


def safe_result(value, depth=0):
    if depth > 5:
        return str(value)[:500]

    if value is None or isinstance(
        value, (str, int, float, bool)
    ):
        return value

    if isinstance(value, dict):
        return {
            str(k): safe_result(v, depth + 1)
            for k, v in list(value.items())[:50]
        }

    if isinstance(value, (list, tuple)):
        return [
            safe_result(v, depth + 1)
            for v in value[:50]
        ]

    return str(value)[:500]


# ==========================================
# EXPIRED SESSION CLEANER
# ==========================================

async def session_cleaner():
    while True:
        await asyncio.sleep(300)

        now = time.time()
        expired = []

        async with sessions_lock:
            for token, session in list(sessions.items()):
                if now - session.last_seen > SESSION_TTL:
                    expired.append(
                        sessions.pop(token)
                    )

        for session in expired:
            await close_client(session.client)


@app.on_event("startup")
async def startup():
    global cleanup_task
    cleanup_task = asyncio.create_task(session_cleaner())


@app.on_event("shutdown")
async def shutdown():
    global cleanup_task

    if cleanup_task:
        cleanup_task.cancel()

        try:
            await cleanup_task
        except asyncio.CancelledError:
            pass

    async with sessions_lock:
        active = list(sessions.values())
        sessions.clear()

    for session in active:
        await close_client(session.client)


# ==========================================
# HEALTH AND HOME
# ==========================================

@app.get("/")
async def home():
    return {
        "app": APP_NAME,
        "version": APP_VERSION,
        "status": "online",
        "mode": "DEMO_ONLY",
        "message": "SHIBL server is running",
    }


@app.get("/health")
async def health():
    return {
        "ok": True,
        "app": APP_NAME,
        "status": "online",
        "mode": "DEMO_ONLY",
    }


# ==========================================
# QUOTEX LOGIN
# ==========================================

@app.post("/api/login")
async def login(data: LoginRequest):

    token = secrets.token_urlsafe(36)

    user_folder = hashlib.sha256(
        token.encode()
    ).hexdigest()

    user_root = SESSION_ROOT / user_folder
    user_root.mkdir(parents=True, exist_ok=True)

    client = None

    try:
        client = Quotex(
            email=str(data.email),
            password=data.password,
            lang="en",
            root_path=str(user_root),
            user_data_dir=str(user_root / "browser"),
        )

        # DEMO ONLY
        client.account_is_demo = 1

        connected, reason = await asyncio.wait_for(
            client.connect(),
            timeout=CONNECT_TIMEOUT,
        )

        if not connected:
            raise HTTPException(
                502,
                "تعذر الاتصال بحساب Quotex. تحقق من البيانات أو رمز التحقق."
            )

        # تأكيد وضع DEMO
        client.account_is_demo = 1

        if getattr(client, "account_is_demo", 1) != 1:
            raise HTTPException(
                403,
                "تعذر تأكيد وضع الحساب التجريبي"
            )

        session = UserSession(
            token=token,
            client=client,
            mode="DEMO",
        )

        async with sessions_lock:
            sessions[token] = session

        balance = None

        try:
            async with session.lock:
                balance = await session.client.get_balance()
        except Exception:
            balance = None

        return {
            "ok": True,
            "app": APP_NAME,
            "connected": True,
            "mode": "DEMO",
            "sessionToken": token,
            "balance": safe_result(balance),
            "message": "تم الاتصال بالحساب التجريبي",
        }

    except HTTPException:
        await close_session(token)
        if client:
            await close_client(client)
        raise

    except Exception as exc:
        await close_session(token)
        if client:
            await close_client(client)

        raise HTTPException(
            502,
            safe_error(exc),
        )


# ==========================================
# ACCOUNT INFORMATION
# ==========================================

@app.get("/api/account")
async def account(
    authorization: Optional[str] = Header(default=None),
):

    session = await get_session(authorization)

    async with session.lock:
        try:
            balance = await session.client.get_balance()
        except Exception as exc:
            raise HTTPException(
                502,
                safe_error(exc),
            )

    return {
        "ok": True,
        "connected": True,
        "mode": "DEMO",
        "balance": safe_result(balance),
    }


# ==========================================
# TRADE COMMAND
# ==========================================

@app.post("/api/command")
async def command(
    data: TradeRequest,
    authorization: Optional[str] = Header(default=None),
):

    session = await get_session(authorization)

    asset = data.asset.upper()
    direction = data.direction.lower()

    if direction not in {"call", "put"}:
        raise HTTPException(
            400,
            "الاتجاه يجب أن يكون call أو put",
        )

    if not re.fullmatch(r"[A-Z0-9_]{3,30}", asset):
        raise HTTPException(
            400,
            "رمز الأصل غير صالح",
        )

    if not math.isfinite(data.amount):
        raise HTTPException(
            400,
            "قيمة الصفقة غير صالحة",
        )

    if not MIN_STAKE <= data.amount <= MAX_STAKE:
        raise HTTPException(
            400,
            f"قيمة الصفقة يجب أن تكون بين {MIN_STAKE} و {MAX_STAKE}",
        )

    if not 1 <= data.duration <= 3600:
        raise HTTPException(
            400,
            "مدة الصفقة غير صالحة",
        )

    if session.mode != "DEMO":
        raise HTTPException(
            403,
            "هذا السيرفر يسمح بالتداول التجريبي فقط",
        )

    async with session.lock:
        try:
            # لا نرسل الأمر إلا إذا كان وضع المكتبة DEMO
            if getattr(
                session.client,
                "account_is_demo",
                None,
            ) != 1:
                raise HTTPException(
                    403,
                    "تم رفض الأمر: وضع الحساب ليس DEMO",
                )

            success, result = await session.client.buy(
                data.amount,
                asset,
                direction,
                data.duration,
            )

        except HTTPException:
            raise

        except Exception as exc:
            raise HTTPException(
                502,
                safe_error(exc),
            )

    if not success:
        raise HTTPException(
            502,
            "لم تؤكد المنصة قبول الأمر. لم يتم تحويله إلى أصل آخر.",
        )

    return {
        "ok": True,
        "mode": "DEMO",
        "accepted": True,
        "asset": asset,
        "direction": direction,
        "amount": data.amount,
        "duration": data.duration,
        "result": safe_result(result),
        "message": (
            "أكدت المنصة قبول الأمر. "
            "هذا لا يعني انتهاء الصفقة أو تحقيق ربح."
        ),
    }


# ==========================================
# LOGOUT
# ==========================================

@app.post("/api/logout")
async def logout(
    authorization: Optional[str] = Header(default=None),
):

    token = get_token(authorization)

    await close_session(token)

    return {
        "ok": True,
        "message": "تم تسجيل الخروج وإغلاق الجلسة",
    }


# ==========================================
# SERVER INFORMATION
# ==========================================

@app.get("/api/info")
async def info():
    return {
        "app": APP_NAME,
        "version": APP_VERSION,
        "broker": "Quotex",
        "mode": "DEMO_ONLY",
        "min_stake": MIN_STAKE,
        "max_stake": MAX_STAKE,
        "session_ttl": SESSION_TTL,
    }
