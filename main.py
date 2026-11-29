import base64
import httpx

from urllib.parse import urlencode
from fastapi import Request
from fastapi.responses import HTMLResponse, RedirectResponse
import asyncio
import hashlib
import os
import secrets
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional

from fastapi import FastAPI, Header, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel, Field, EmailStr

from pyquotex.stable_api import Quotex

APP_NAME = "SHIBL"
SESSION_TTL = int(os.getenv("SESSION_TTL", "43200"))
MAX_STAKE = float(os.getenv("MAX_STAKE", "5"))
MIN_STAKE = float(os.getenv("MIN_STAKE", "1"))
SESSION_ROOT = Path(os.getenv("SESSION_ROOT", "/tmp/shibl_sessions"))
SESSION_ROOT.mkdir(parents=True, exist_ok=True)

app = FastAPI(
    title="SHIBL API",
    version="1.0.0",
    description="SHIBL demo-only Quotex connection server",
)

origins = [
    item.strip()
    for item in os.getenv("CORS_ORIGINS", "*").split(",")
    if item.strip()
]
app.add_middleware(
    CORSMiddleware,
    allow_origins=origins,
    allow_credentials=origins != ["*"],
    allow_methods=["GET", "POST"],
    allow_headers=["Authorization", "Content-Type"],
)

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


class LoginRequest(BaseModel):
    email: EmailStr
    password: str = Field(min_length=1, max_length=256)


class TradeRequest(BaseModel):
    asset: str = Field(min_length=3, max_length=30)
    direction: str
    amount: float = Field(gt=0)
    duration: int = Field(gt=0, le=3600)


def safe_error(exc: Exception) -> str:
    # لا نعيد تفاصيل الاستثناء التي قد تحتوي بيانات حساسة.
    name = type(exc).__name__
    if name in {"TimeoutError", "ConnectionError"}:
        return "تعذر الاتصال بالمنصة. حاول مرة أخرى."
    return "فشل تنفيذ الطلب. تحقق من الاتصال والإعدادات."


def get_token(authorization: Optional[str]) -> str:
    if not authorization or not authorization.lower().startswith("bearer "):
        raise HTTPException(401, "يلزم تسجيل الدخول")
    token = authorization.split(" ", 1)[1].strip()
    if not token:
        raise HTTPException(401, "رمز الجلسة غير صالح")
    return token


async def get_session(authorization: Optional[str]) -> UserSession:
    token = get_token(authorization)
    async with sessions_lock:
        session = sessions.get(token)
        if not session:
            raise HTTPException(401, "الجلسة غير موجودة أو انتهت")
        if time.time() - session.last_seen > SESSION_TTL:
            sessions.pop(token, None)
            try:
                await session.client.close()
            except Exception:
                pass
            raise HTTPException(401, "انتهت الجلسة، سجل الدخول مجدداً")
        session.last_seen = time.time()
        return session


async def close_session(token: str):
    async with sessions_lock:
        session = sessions.pop(token, None)
    if session:
        try:
            await session.client.close()
        except Exception:
            pass


@app.get("/")
async def home():
    return {
        "app": APP_NAME,
        "status": "online",
        "mode": "DEMO_ONLY",
        "message": "SHIBL server is running",
    }


@app.get("/health")
async def health():
    return {"ok": True, "app": APP_NAME, "mode": "DEMO_ONLY"}


@app.post("/api/login")
async def login(data: LoginRequest):
    # لا نقبل وضع REAL في هذا الإصدار.
    token = secrets.token_urlsafe(36)
    user_folder = hashlib.sha256(token.encode()).hexdigest()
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

        # إجبار المكتبة على حساب التدريب قبل بدء الاتصال.
        client.account_is_demo = 1
        connected, reason = await asyncio.wait_for(
            client.connect(), timeout=45
        )

        if not connected:
            await client.close()
            raise HTTPException(
                status_code=502,
                detail="تعذر الاتصال بحساب Quotex التجريبي. تحقق من البيانات أو رمز التحقق.",
            )

        # تأكيد أن وضع الحساب المطلوب هو DEMO.
        client.account_is_demo = 1

        session = UserSession(token=token, client=client)
        async with sessions_lock:
            sessions[token] = session

        balance = None
        try:
            balance = await client.get_balance()
        except Exception:
            pass

        return {
            "ok": True,
            "app": APP_NAME,
            "connected": True,
            "mode": "DEMO",
            "sessionToken": token,
            "balance": balance,
            "message": "تم الاتصال بالحساب التجريبي",
        }

    except HTTPException:
        raise
    except Exception as exc:
        if client:
            try:
                await client.close()
            except Exception:
                pass
        raise HTTPException(502, safe_error(exc))


@app.get("/api/account")
async def account(authorization: Optional[str] = Header(default=None)):
    session = await get_session(authorization)
    async with session.lock:
        try:
            balance = await session.client.get_balance()
        except Exception as exc:
            raise HTTPException(502, safe_error(exc))

    return {
        "ok": True,
        "connected": True,
        "mode": "DEMO",
        "balance": balance,
    }


@app.post("/api/command")
async def command(
    data: TradeRequest,
    authorization: Optional[str] = Header(default=None),
):
    session = await get_session(authorization)

    asset = data.asset.strip().upper()
    direction = data.direction.strip().lower()

    if direction not in {"call", "put"}:
        raise HTTPException(400, "الاتجاه يجب أن يكون call أو put")

    if not asset.replace("_", "").isalnum():
        raise HTTPException(400, "رمز الأصل غير صالح")

    if not MIN_STAKE <= data.amount <= MAX_STAKE:
        raise HTTPException(
            400,
            f"قيمة الصفقة يجب أن تكون بين {MIN_STAKE} و {MAX_STAKE}",
        )

    # لا يوجد مسار للتداول الحقيقي في هذا السيرفر.
    if session.mode != "DEMO" or getattr(
        session.client, "account_is_demo", 1
    ) != 1:
        raise HTTPException(403, "هذا السيرفر يسمح بالتداول التجريبي فقط")

    async with session.lock:
        try:
            # لا نغيّر الأصل تلقائياً إذا فشل.
            success, result = await session.client.buy(
                data.amount,
                asset,
                direction,
                data.duration,
            )
        except Exception as exc:
            raise HTTPException(502, safe_error(exc))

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
        "result": result if isinstance(result, (str, int, float, bool, dict, list)) else str(result),
        "message": "أرسلت المنصة تأكيد قبول الأمر، وهذا لا يعني أن الصفقة انتهت أو ربحت.",
    }


@app.post("/api/logout")
async def logout(authorization: Optional[str] = Header(default=None)):
    token = get_token(authorization)
    await close_session(token)
    return {"ok": True, "message": "تم تسجيل الخروج وإغلاق الجلسة"}


@app.on_event("shutdown")
async def shutdown():
    async with sessions_lock:
        active = list(sessions.values())
        sessions.clear()
    for session in active:
        try:
            await session.client.close()
        except Exception:
            pass
