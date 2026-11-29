import base64
import httpx
import json 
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

# ==========================================
# DERIV OAUTH 2.0 + PKCE
# ==========================================

DERIV_APP_ID = os.getenv("DERIV_APP_ID", "")
DERIV_REDIRECT_URI = os.getenv(
    "DERIV_REDIRECT_URI",
    "https://api-quotex9-5.onrender.com/oauth-callback"
)

DERIV_CLIENT_ID = os.getenv("DERIV_CLIENT_ID", DERIV_APP_ID)
DERIV_AUTH_URL = "https://auth.deriv.com/oauth2/auth"
DERIV_TOKEN_URL = "https://auth.deriv.com/oauth2/token"

DERIV_FRONTEND_URL = os.getenv(
    "DERIV_FRONTEND_URL",
    "https://api-quotex8-3.onrender.com"
)

DERIV_SCOPES = os.getenv(
    "DERIV_SCOPES",
    "trade account_manage"
)

# تخزين مؤقت لحالات OAuth والجلسات.
# في الإنتاج متعدد النسخ، استبدله بقاعدة Redis مشتركة.
deriv_pending = {}
deriv_sessions = {}


def create_pkce():
    verifier = secrets.token_urlsafe(64)

    digest = hashlib.sha256(
        verifier.encode("ascii")
    ).digest()

    challenge = base64.urlsafe_b64encode(
        digest
    ).decode("ascii").rstrip("=")

    return verifier, challenge


@app.get("/deriv/login")
async def deriv_login():
    if not DERIV_CLIENT_ID:
        raise HTTPException(500, "DERIV_CLIENT_ID غير مضبوط")

    if not DERIV_REDIRECT_URI.startswith("https://"):
        raise HTTPException(500, "يجب استخدام HTTPS")

    state = secrets.token_urlsafe(32)
    verifier, challenge = create_pkce()

    deriv_pending[state] = {
        "verifier": verifier,
        "created": time.time()
    }

    # تنظيف الطلبات القديمة
    for old_state, item in list(deriv_pending.items()):
        if time.time() - item["created"] > 600:
            deriv_pending.pop(old_state, None)

    params = {
        "response_type": "code",
        "client_id": DERIV_CLIENT_ID,
        "redirect_uri": DERIV_REDIRECT_URI,
        "scope": DERIV_SCOPES,
        "state": state,
        "code_challenge": challenge,
        "code_challenge_method": "S256"
    }

    return RedirectResponse(
        DERIV_AUTH_URL + "?" + urlencode(params),
        status_code=302
    )


@app.get("/oauth-callback", response_class=HTMLResponse)
async def deriv_callback(
    request: Request,
    code: str = "",
    state: str = "",
    error: str = ""
):
    if error:
        raise HTTPException(
            400,
            "تم رفض تسجيل الدخول أو إلغاؤه من Deriv"
        )

    if not code or not state:
        raise HTTPException(400, "بيانات OAuth ناقصة")

    pending = deriv_pending.pop(state, None)

    if not pending:
        raise HTTPException(
            400,
            "حالة تسجيل الدخول غير صالحة أو منتهية"
        )

    if time.time() - pending["created"] > 600:
        raise HTTPException(400, "انتهت مهلة تسجيل الدخول")

    try:
        async with httpx.AsyncClient(timeout=30) as client:
            response = await client.post(
                DERIV_TOKEN_URL,
                data={
                    "grant_type": "authorization_code",
                    "client_id": DERIV_CLIENT_ID,
                    "code": code,
                    "code_verifier": pending["verifier"],
                    "redirect_uri": DERIV_REDIRECT_URI
                },
                headers={
                    "Content-Type": "application/x-www-form-urlencoded"
                }
            )

        if response.status_code != 200:
            raise HTTPException(
                502,
                "Deriv رفض تبادل رمز التفويض. تحقق من إعدادات OAuth."
            )

        token_data = response.json()
        access_token = token_data.get("access_token")
        expires_in = int(token_data.get("expires_in", 0))

        if not access_token or expires_in <= 0:
            raise HTTPException(
                502,
                "لم يرجع Deriv رمز دخول صالحاً"
            )

        session_id = secrets.token_urlsafe(48)

        deriv_sessions[session_id] = {
            "access_token": access_token,
            "expires_at": time.time() + expires_in,
            "created": time.time()
        }

        
        page = f"""
        <!doctype html>
        <html lang="ar" dir="rtl">
        <meta charset="utf-8">
        <meta name="viewport" content="width=device-width, initial-scale=1">
        <title>شبل التداول</title>
        <body style="background:#030304;color:#FFE58F;
        font-family:Arial;text-align:center;padding:40px">
        <h2>تم ربط Deriv بنجاح</h2>
        <p>يمكنك العودة إلى شبل التداول.</p>
        <script>
        const origin = {json.dumps(DERIV_FRONTEND_URL)};
        const sessionId = {json.dumps(session_id)};
        if (window.opener) {{
          window.opener.postMessage(
            {{type: "SHIBL_DERIV_AUTH", sessionId}},
            origin
          );
          window.close();
        }}
        </script>
        </body></html>
        """

        return HTMLResponse(page)


        return result

    except HTTPException:
        raise
    except Exception:
        raise HTTPException(
            502,
            "تعذر إكمال الاتصال بخدمة Deriv"
        )

def get_deriv_session(authorization: Optional[str]):
    if not authorization or not authorization.startswith("Bearer "):
        raise HTTPException(401, "سجل الدخول إلى Deriv أولاً")

    session_id = authorization.split(" ", 1)[1].strip()
    session = deriv_sessions.get(session_id)

    if not session:
        raise HTTPException(401, "جلسة Deriv غير موجودة")

    if time.time() >= session["expires_at"]:
        deriv_sessions.pop(session_id, None)
        raise HTTPException(401, "انتهت صلاحية الدخول، سجل مجدداً")

    return session



@app.get("/api/deriv/status")
async def deriv_status(authorization: Optional[str] = Header(default=None)):
    session = get_deriv_session(authorization)


    return {
        "ok": True,
        "connected": True,
        "broker": "Deriv",
        "expires_at": session["expires_at"]
    }


@app.get("/api/deriv/accounts")
async def deriv_status(authorization: Optional[str] = Header(default=None)):
    session = get_deriv_session(authorization)


    try:
        async with httpx.AsyncClient(timeout=30) as client:
            response = await client.get(
                "https://api.derivws.com/trading/v1/options/accounts",
                headers={
                    "Authorization": "Bearer " + session["access_token"]
                }
            )

        if response.status_code == 401:
            raise HTTPException(401, "رمز Deriv غير صالح أو منتهي")

        if response.status_code != 200:
            raise HTTPException(502, "تعذر جلب حسابات Deriv")

        return response.json()

    except HTTPException:
        raise
    except Exception:
        raise HTTPException(502, "فشل الاتصال بواجهة Deriv")
