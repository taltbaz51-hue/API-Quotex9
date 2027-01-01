DEFAULT_ASSET = "EURUSD_otc"
DEFAULT_PERIOD = 60
ALLOWED_PERIODS = [5, 15, 30, 60, 120, 180, 300, 600, 900, 1800, 3600]

import os
import asyncio
from datetime import datetime, timezone
from pathlib import Path
from contextlib import asynccontextmanager

from fastapi import WebSocket, WebSocketDisconnect, FastAPI, HTTPException, Header, Depends, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, StreamingResponse, Response
from starlette.background import BackgroundTask
from pydantic import BaseModel, Field
import hmac
import base64
import time
from dotenv import load_dotenv

import quotex_client as qc
from quotex_client import normalize_symbol, bridge_enabled, real_allowed
from user_state import PerUser, current_uid


# Every broker call is bound to the signed-in user of the current request/task.
async def connect_account(account_type="PRACTICE"):
    return await qc.connect_account(current_uid.get(), account_type)

def connection_status():
    return qc.connection_status(current_uid.get(-1))

async def get_account(): return await qc.get_account(current_uid.get())
async def get_assets(market="STANDARD"): return await qc.get_assets(current_uid.get(), market)
async def get_candles(symbol, period=60): return await qc.get_candles(current_uid.get(), symbol, period)
async def switch_asset(symbol, period=60): return await qc.switch_asset(current_uid.get(), symbol, period)
async def live_candle(symbol, period): return await qc.live_candle(current_uid.get(), symbol, period)
async def platform_time(): return await qc.platform_time(current_uid.get())
async def place_order(*a): return await qc.place_order(current_uid.get(), *a)
async def check_result(info, timeout=None): return await qc.check_result(current_uid.get(), info, timeout)
async def close_client(): await qc.close_client(current_uid.get())


async def _drop_user(uid: int):
    """Stop everything belonging to one user (logout, revoke, disable)."""
    task = _feeder.data.get(uid, {}).get("task")
    if task:
        task.cancel()
    await qc.forget_user(uid)
    for state in (_feeder, connection_state, _want, _open_pairs, _payouts, _busy, _blocked,
                  _names, _closed_pairs, _focus, _bridge_market_cache):
        state.drop(uid)


async def _reap_idle():
    while True:
        await asyncio.sleep(60)
        for uid in qc.idle_users(float(os.getenv("SHIBL_IDLE_MINUTES", "30")) * 60):
            task = _feeder.data.get(uid, {}).get("task")
            if task:
                task.cancel()
            await qc.close_client(uid)

load_dotenv(os.path.join(os.path.dirname(os.path.abspath(__file__)), ".env"), override=False)

import user_store

APP_NAME = "𓃦 شـبـل الـتـداول 𓃦"
VERSION = "0.3.6"

connection_lock = __import__("asyncio").Lock()

connection_state = PerUser({
    "connected": False,
    "account_type": None,
    "account_ready": False,
    "account_verified": False,
    "message": "Not connected",
    "last_check": None,
})


@asynccontextmanager
async def lifespan(app: FastAPI):
    reaper = asyncio.create_task(_reap_idle())
    yield
    reaper.cancel()
    for state in list(_feeder.data.values()):
        if state.get("task"):
            state["task"].cancel()
    await qc.close_all()


app = FastAPI(
    title=APP_NAME,
    version=VERSION,
    lifespan=lifespan,
)

import os, hmac, hashlib, time
from fastapi import Request, Response, HTTPException, Depends
from pydantic import BaseModel

OWNER_CODE = os.environ["OWNER_CODE"]
SECRET = os.environ["SECRET_KEY"].encode()
AGE = 60 * 60 * 24 * 365

def sign(exp: str) -> str:
    return hmac.new(SECRET, f"{exp}:{OWNER_CODE}".encode(), hashlib.sha256).hexdigest()

class Login(BaseModel):
    code: str

def require_owner(request: Request):
    exp, _, sig = request.cookies.get("owner", "").partition(".")
    if not (exp.isdigit() and int(exp) > time.time()
            and hmac.compare_digest(sig.encode(), sign(exp).encode())):
        raise HTTPException(401, "سجّل الدخول")

@app.post("/api/owner/login")
def owner_login(data: Login, response: Response):
    if not hmac.compare_digest(data.code.encode(), OWNER_CODE.encode()):
        time.sleep(2)
        raise HTTPException(403, "الرمز غير صحيح")
    exp = str(int(time.time()) + AGE)
    response.set_cookie("owner", f"{exp}.{sign(exp)}", max_age=AGE,
                        httponly=True, secure=True, samesite="strict")
    return {"ok": True}

@app.post("/api/owner/logout")
def owner_logout(response: Response):
    response.delete_cookie("owner", secure=True, httponly=True, samesite="strict")
    return {"ok": True}

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=False,
    allow_methods=["*"],
    allow_headers=["*"],
)


class ConnectRequest(BaseModel):
    account_type: str = "PRACTICE"
    confirm_real: bool = False


class MarketCategoryRequest(BaseModel):
    market: str = "STANDARD"


class MarketSwitchRequest(BaseModel):
    asset: str
    period: int = 60


class BridgeCandlesRequest(BaseModel):
    pair: str
    market: str
    frame: int = 60
    candles: list[dict]
    higher_timeframe_candles: list[dict] = Field(default_factory=list)


class AuthRequest(BaseModel):
    username: str
    password: str
    activation_key: str = ""

class AccessActivateRequest(BaseModel):
    key: str
    device_key: str

class OwnerLoginRequest(BaseModel):
    pin: str
    device_key: str

class OwnerPinChangeRequest(BaseModel):
    current_pin: str
    new_pin: str

class ActivationKeyRequest(BaseModel):
    duration_hours: int | None = None
    duration_days: int | None = None


class DeviceSessionRequest(BaseModel):
    device_key: str


class OwnerResumeRequest(BaseModel):
    device_key: str
    recovery_key: str


class MemoryRequest(BaseModel):
    key: str
    value: object


class LearningResultRequest(BaseModel):
    signal_id: str
    outcome: str


async def current_user(authorization: str = Header(default="")):
    scheme, _, token = authorization.partition(" ")
    if scheme.lower() != "bearer" or not token:
        raise HTTPException(401, "سجل الدخول إلى حساب SHIBL أولاً")
    user = user_store.resolve_token(token)
    if not user:
        raise HTTPException(401, "جلسة المستخدم غير صالحة أو انتهت؛ سجل الدخول مجدداً")
    current_uid.set(user["id"])
    qc.touch(user["id"])
    return {**user, "token": token}


_OWNER_SESSIONS = {}
_OWNER_FAILURES = {}

def _owner_pin_hash(pin: str, salt: bytes) -> str:
    import hashlib
    return hashlib.pbkdf2_hmac("sha256", pin.encode(), salt, 310000).hex()

def _owner_pin_record():
    stored = user_store.get_owner_config("pin_record")
    configured = os.getenv("SHIBL_OWNER_PIN", "").strip()
    # The owner PIN is supplied only through the server environment; never ship it in source.
    if stored:
        return stored
    if len(configured) < 16:
        raise HTTPException(503, "اضبط SHIBL_OWNER_PIN بطول 16 حرفاً على الأقل في إعدادات السيرفر")
    salt = os.urandom(16)
    record = salt.hex() + ":" + _owner_pin_hash(configured, salt)
    user_store.set_owner_config("pin_record", record)
    return record

def _owner_device_digest(device_key: str) -> str:
    if not device_key or len(device_key) < 24 or len(device_key) > 256:
        raise HTTPException(400, "معرّف جهاز المالك غير صالح")
    return __import__("hashlib").sha256(device_key.encode("utf-8")).hexdigest()

def _owner_device_record():
    return os.getenv("SHIBL_OWNER_DEVICE", "").strip() or user_store.get_owner_config("owner_device_hash")

@app.get("/api/owner/device-check")
async def owner_device_check(x_owner_device: str = Header(default="")):
    record = _owner_device_record()
    if not record:
        return {"ok": True, "is_owner_device": False, "claim_available": True}
    try:
        digest = _owner_device_digest(x_owner_device)
    except HTTPException:
        return {"ok": True, "is_owner_device": False, "claim_available": False}
    return {"ok": True, "is_owner_device": hmac.compare_digest(digest, record), "claim_available": False}

def _owner_valid(token: str, device_key: str) -> bool:
    session = _OWNER_SESSIONS.get(token)
    if not session or session.get("expires", 0) <= int(time.time()):
        _OWNER_SESSIONS.pop(token, None)
        return False
    try:
        digest = _owner_device_digest(device_key)
    except HTTPException:
        return False
    return hmac.compare_digest(digest, session.get("device_hash", ""))

def require_admin(x_admin_key: str = Header(default=""), x_owner_session: str = Header(default=""), x_owner_device: str = Header(default="")):
    if x_owner_session and _owner_valid(x_owner_session, x_owner_device):
        return True
    expected = os.getenv("SHIBL_ADMIN_KEY", "").strip()
    if expected and hmac.compare_digest(x_admin_key, expected) and _owner_device_record():
        try:
            digest = _owner_device_digest(x_owner_device)
            if hmac.compare_digest(digest, _owner_device_record()):
                return True
        except HTTPException:
            pass
    raise HTTPException(403, "صلاحية المالك غير متاحة من هذا الجهاز")

@app.post("/api/access/activate")
async def access_activate(data: AccessActivateRequest):
    try:
        result = user_store.activate_with_key(data.device_key, data.key)
        return {"ok": True, "role": "user", **result}
    except ValueError as exc:
        raise HTTPException(400, str(exc))

import os, hmac, hashlib, time
from fastapi import Request, Response, HTTPException, Depends
from pydantic import BaseModel

OWNER_CODE = os.environ["OWNER_CODE"]
SECRET = os.environ["SECRET_KEY"].encode()
AGE = 60 * 60 * 24 * 365  # سنة

def sign(exp: str) -> str:
    return hmac.new(SECRET, f"{exp}:{OWNER_CODE}".encode(), hashlib.sha256).hexdigest()

class Login(BaseModel):
    code: str

@app.post("/api/owner/login")
def owner_login(data: Login, response: Response):
    if not hmac.compare_digest(data.code.encode(), OWNER_CODE.encode()):
        time.sleep(2)
        raise HTTPException(403, "الرمز غير صحيح")
    exp = str(int(time.time()) + AGE)
    response.set_cookie("owner", f"{exp}.{sign(exp)}", max_age=AGE,
                        httponly=True, secure=True, samesite="strict")
    return {"ok": True}

def require_owner(request: Request):
    exp, _, sig = request.cookies.get("owner", "").partition(".")
    if not (exp.isdigit() and int(exp) > time.time()
            and hmac.compare_digest(sig.encode(), sign(exp).encode())):
        raise HTTPException(401, "سجّل الدخول")



@app.post("/api/owner/resume")
async def owner_resume(data: OwnerResumeRequest):
    device_digest = _owner_device_digest(data.device_key)
    bound_device = _owner_device_record()
    if not bound_device or not hmac.compare_digest(device_digest, bound_device):
        raise HTTPException(403, "هذا الهاتف غير معتمد كجهاز المالك")
    stored_hash = user_store.get_owner_config("owner_recovery_hash") or ""
    supplied_hash = __import__("hashlib").sha256(data.recovery_key.encode()).hexdigest()
    if not stored_hash or not hmac.compare_digest(supplied_hash, stored_hash):
        raise HTTPException(401, "مفتاح استعادة المالك غير صالح")
    now = int(time.time())
    token = __import__("secrets").token_urlsafe(48)
    _OWNER_SESSIONS[token] = {"expires": now + 3600, "device_hash": device_digest}
    return {"ok": True, "role": "owner", "owner_session": token, "expires_in": 3600}


@app.post("/api/access/resume")
async def access_resume(data: DeviceSessionRequest):
    try:
        token_hash = __import__("hashlib").sha256(data.device_key.encode("utf-8")).hexdigest()
        user = user_store.resolve_token(data.device_key)
        if not user:
            raise HTTPException(401, "لا يوجد اشتراك صالح على هذا الجهاز")
        if user.get("role") != "user":
            raise HTTPException(403, "هذا الجهاز ليس جهاز مشترك")
        return {"ok": True, "role": "user", "token": data.device_key, "user": user}
    except HTTPException:
        raise
    except Exception:
        raise HTTPException(400, "تعذر استعادة الاشتراك")

@app.post("/api/owner/login")
async def owner_login(data: OwnerLoginRequest):
    device_digest = _owner_device_digest(data.device_key)
    bound_device = _owner_device_record()
    if bound_device and not hmac.compare_digest(device_digest, bound_device):
        raise HTTPException(403, "هذا الهاتف غير معتمد كجهاز المالك")
    now = int(time.time())
    attempts = [x for x in _OWNER_FAILURES.get("global", []) if now - x < 900]
    if len(attempts) >= 8:
        raise HTTPException(429, "محاولات كثيرة؛ حاول بعد 15 دقيقة")
    try:
        salt_hex, expected = _owner_pin_record().split(":", 1)
        actual = _owner_pin_hash(data.pin, bytes.fromhex(salt_hex))
        valid = hmac.compare_digest(actual, expected)
    except Exception:
        valid = False
    if not valid:
        attempts.append(now); _OWNER_FAILURES["global"] = attempts
        raise HTTPException(401, "رمز المالك غير صحيح")
    _OWNER_FAILURES["global"] = []
    if not bound_device:
        user_store.set_owner_config("owner_device_hash", device_digest)
    token = __import__("secrets").token_urlsafe(48)
    _OWNER_SESSIONS[token] = {"expires": now + 3600, "device_hash": device_digest}
    return {"ok": True, "owner_session": token, "expires_in": 3600}

@app.post("/api/owner/logout", dependencies=[Depends(require_admin)])
async def owner_logout(x_owner_session: str = Header(default="")):
    _OWNER_SESSIONS.pop(x_owner_session, None)
    return {"ok": True}

@app.post("/api/owner/pin")
async def owner_change_pin(data: OwnerPinChangeRequest, _: bool = Depends(require_admin)):
    salt_hex, expected = _owner_pin_record().split(":", 1)
    if not hmac.compare_digest(_owner_pin_hash(data.current_pin, bytes.fromhex(salt_hex)), expected):
        raise HTTPException(401, "رمز المالك الحالي غير صحيح")
    if len(data.new_pin) < 12 or len(data.new_pin) > 128:
        raise HTTPException(400, "اجعل رمز المالك 12 حرفاً على الأقل")
    salt = os.urandom(16)
    user_store.set_owner_config("pin_record", salt.hex() + ":" + _owner_pin_hash(data.new_pin, salt))
    _OWNER_SESSIONS.clear()
    user_store.set_owner_config("owner_recovery_hash", "")
    return {"ok": True, "message": "تم تغيير رمز المالك؛ سجّل الدخول مجدداً"}

@app.post("/api/owner/activation-keys", dependencies=[Depends(require_admin)])
async def owner_create_activation_key(data: ActivationKeyRequest):
    try:
        if data.duration_hours is not None:
            hours = data.duration_hours
        elif data.duration_days is not None and data.duration_days in (7, 30, 90, 365, 0):
            hours = data.duration_days * 24
        else:
            raise ValueError("حدد مدة الاشتراك بالساعات")
        key = user_store.create_activation_key(hours)
        return {"ok": True, "activation_key": key, "duration_hours": hours}
    except ValueError as exc:
        raise HTTPException(400, str(exc))

@app.get("/api/owner/users", dependencies=[Depends(require_admin)])
async def owner_users():
    return {"ok": True, "server_time": int(time.time()), "users": user_store.subscription_users()}

@app.post("/api/owner/users/{user_id}/revoke", dependencies=[Depends(require_admin)])
async def owner_revoke_user(user_id: int, revoked: bool = True):
    if not user_store.revoke_subscription(user_id, revoked):
        raise HTTPException(404, "لا يوجد اشتراك مرتبط بهذا الحساب")
    await _drop_user(user_id)
    return {"ok": True, "user_id": user_id, "revoked": revoked}

@app.post("/api/owner/users/{user_id}/renew", dependencies=[Depends(require_admin)])
async def owner_renew_user(user_id: int, duration_days: int = 30):
    try:
        if not user_store.renew_subscription(user_id, duration_days):
            raise HTTPException(404, "لا يوجد اشتراك مرتبط بهذا الحساب")
        return {"ok": True, "user_id": user_id, "duration_days": duration_days}
    except ValueError as exc:
        raise HTTPException(400, str(exc))

@app.post("/api/owner/users/{user_id}/active", dependencies=[Depends(require_admin)])
async def owner_set_user_active(user_id: int, active: bool = True):
    if not user_store.set_user_active(user_id, active):
        raise HTTPException(404, "المستخدم غير موجود")
    await _drop_user(user_id)
    return {"ok": True, "user_id": user_id, "active": active}


@app.post("/api/device/session")
async def create_device_session(data: DeviceSessionRequest):
    if os.getenv("SHIBL_REQUIRE_ACTIVATION", "false").lower() in ("1", "true", "yes", "on"):
        raise HTTPException(403, "يلزم مفتاح اشتراك لإنشاء حساب")
    try:
        return {"ok": True, **user_store.device_session(data.device_key)}
    except ValueError as exc:
        raise HTTPException(400, str(exc))


@app.post("/api/auth/register")
async def auth_register(data: AuthRequest):
    if os.getenv("SHIBL_ALLOW_REGISTRATION", "true").strip().lower() not in ("1", "true", "yes", "on"):
        raise HTTPException(403, "التسجيل الجديد مغلق حالياً")
    try:
        if os.getenv("SHIBL_REQUIRE_ACTIVATION", "false").lower() in ("1", "true", "yes", "on"):
            user_store.register_with_activation(data.username, data.password, data.activation_key)
        else:
            user_store.register(data.username, data.password)
        result = user_store.login(data.username, data.password)
        if not result:
            raise HTTPException(403, "تعذر إنشاء الجلسة؛ تحقق من الاشتراك")
        return {"ok": True, **result}
    except ValueError as exc:
        raise HTTPException(400, str(exc))


@app.post("/api/auth/login")
async def auth_login(data: AuthRequest):
    result = user_store.login(data.username, data.password)
    if not result:
        raise HTTPException(401, "اسم المستخدم أو كلمة المرور غير صحيحة")
    return {"ok": True, **result}


@app.post("/api/auth/logout")
async def auth_logout(user: dict = Depends(current_user)):
    user_store.logout(user["token"])
    await _drop_user(user["id"])
    return {"ok": True}


@app.get("/api/auth/me")
async def auth_me(user: dict = Depends(current_user)):
    return {"ok": True, "user": {k: user[k] for k in ("id", "username", "role")}}


@app.get("/api/admin/users", dependencies=[Depends(require_admin)])
async def admin_list_users():
    return {"ok": True, "users": user_store.list_users()}


@app.post("/api/admin/users/{user_id}/active", dependencies=[Depends(require_admin)])
async def admin_set_user_active(user_id: int, active: bool):
    if not user_store.set_user_active(user_id, active):
        raise HTTPException(404, "المستخدم غير موجود")
    await _drop_user(user_id)
    return {"ok": True, "user_id": user_id, "active": active}


@app.get("/api/user/memory")
async def get_user_memory(user: dict = Depends(current_user)):
    return {"ok": True, "memory": user_store.memory_get(user["id"])}


@app.put("/api/user/memory")
async def set_user_memory(data: MemoryRequest, user: dict = Depends(current_user)):
    try:
        user_store.memory_set(user["id"], data.key, data.value)
        return {"ok": True, "memory": user_store.memory_get(user["id"])}
    except ValueError as exc:
        raise HTTPException(400, str(exc))


@app.delete("/api/user/memory/{key}")
async def delete_user_memory(key: str, user: dict = Depends(current_user)):
    user_store.memory_delete(user["id"], key)
    return {"ok": True}


@app.get("/api/user/settings/{key}")
async def get_user_setting(key: str, user: dict = Depends(current_user)):
    return {"ok": True, "key": key, "value": user_store.setting_get(user["id"], key)}


@app.put("/api/user/settings/{key}")
async def set_user_setting(key: str, value: dict, user: dict = Depends(current_user)):
    try:
        user_store.setting_set(user["id"], key, value)
        return {"ok": True, "key": key, "value": value}
    except ValueError as exc:
        raise HTTPException(400, str(exc))



# ==================================================
# PRIVATE REMOTE BROWSER (OWNER-ONLY, SAME-ORIGIN PROXY)
# ==================================================

_BROWSER_PREFIX = "/browser"
_BROWSER_COOKIE = "shibl_browser_session"

def _browser_configured() -> bool:
    return bool(os.getenv("SHIBL_BROWSER_INTERNAL_URL", "").strip() and
                os.getenv("SHIBL_BROWSER_USER", "").strip() and
                os.getenv("SHIBL_BROWSER_PASSWORD", "").strip() and
                os.getenv("SHIBL_BRIDGE_KEY", "").strip())

def _browser_cookie_value(expires: int) -> str:
    secret = os.getenv("SHIBL_BRIDGE_KEY", "").encode()
    payload = f"owner:{expires}"
    signature = hmac.new(secret, payload.encode(), "sha256").hexdigest()
    raw = f"{payload}:{signature}".encode()
    return base64.urlsafe_b64encode(raw).decode().rstrip("=")

def _browser_cookie_valid(value: str | None) -> bool:
    if not value or not os.getenv("SHIBL_BRIDGE_KEY", "").strip():
        return False
    try:
        raw = base64.urlsafe_b64decode(value + "=" * (-len(value) % 4)).decode()
        owner, expires_text, signature = raw.split(":", 2)
        expires = int(expires_text)
        payload = f"{owner}:{expires}"
        expected = hmac.new(os.getenv("SHIBL_BRIDGE_KEY", "").encode(), payload.encode(), "sha256").hexdigest()
        return owner == "owner" and expires >= int(time.time()) and hmac.compare_digest(signature, expected)
    except Exception:
        return False

def _browser_upstream(path: str, query: str = "") -> str:
    base = os.getenv("SHIBL_BROWSER_INTERNAL_URL", "").strip().rstrip("/")
    if base and "://" not in base:
        base = "http://" + base
    target = f"{base}/browser/{path.lstrip('/')}"
    return target + (f"?{query}" if query else "")

def _browser_auth_header() -> str:
    raw = f"{os.getenv('SHIBL_BROWSER_USER', '')}:{os.getenv('SHIBL_BROWSER_PASSWORD', '')}".encode()
    return "Basic " + base64.b64encode(raw).decode()

@app.post("/api/browser/session")
async def browser_session(response: Response, _: bool = Depends(require_admin)):
    if not _browser_configured():
        raise HTTPException(503, "خدمة المتصفح البعيد غير مهيأة في Render بعد")
    expires = int(time.time()) + 1800
    response.set_cookie(
        key=_BROWSER_COOKIE, value=_browser_cookie_value(expires),
        max_age=1800, httponly=True, secure=bool(os.getenv("RENDER_EXTERNAL_HOSTNAME")),
        samesite="lax", path="/browser/"
    )
    return {"ok": True, "url": "/browser/", "expires_in": 1800,
            "scope": "owner_only", "control": "manual_remote_desktop"}

@app.get("/api/browser/status")
async def browser_status(x_admin_key: str = Header(default=""), x_owner_device: str = Header(default="")):
    expected = os.getenv("SHIBL_ADMIN_KEY", "").strip()
    try:
        digest = _owner_device_digest(x_owner_device)
    except HTTPException:
        digest = ""
    bound = _owner_device_record() or ""
    if not expected or not bound or not hmac.compare_digest(x_admin_key, expected) or not hmac.compare_digest(digest, bound):
        raise HTTPException(403, "صلاحية المالك مطلوبة من جهاز المالك المعتمد")
    return {"ok": True, "configured": _browser_configured(),
            "mode": "private_remote_desktop" if _browser_configured() else "disabled",
            "automated_platform_actions": False,
            "message": "المتصفح يعرض جلسة مرئية يتحكم بها المالك يدوياً؛ لا يجمع بيانات الحساب ولا ينفذ صفقات."}

@app.api_route("/browser/{path:path}", methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS", "HEAD"])
async def browser_http_proxy(path: str, request: Request):
    if not _browser_cookie_valid(request.cookies.get(_BROWSER_COOKIE)):
        raise HTTPException(401, "افتح جلسة المتصفح من زر المالك داخل شبل")
    if not _browser_configured():
        raise HTTPException(503, "خدمة المتصفح البعيد غير مهيأة")
    import httpx
    blocked = {"host", "connection", "content-length", "transfer-encoding", "authorization", "proxy-authorization"}
    headers = {k: v for k, v in request.headers.items() if k.lower() not in blocked}
    headers["Authorization"] = _browser_auth_header()
    headers["X-Forwarded-Proto"] = "https" if os.getenv("RENDER_EXTERNAL_HOSTNAME") else request.url.scheme
    headers["X-Forwarded-Host"] = request.headers.get("host", "")
    if request.client:
        headers["X-Forwarded-For"] = request.client.host
    body = await request.body()
    url = _browser_upstream(path, request.url.query)
    client = httpx.AsyncClient(timeout=httpx.Timeout(3600.0, connect=15.0), follow_redirects=False)
    try:
        upstream_request = client.build_request(request.method, url, headers=headers, content=body)
        upstream = await client.send(upstream_request, stream=True)
    except Exception as exc:
        await client.aclose()
        raise HTTPException(502, f"تعذر الوصول إلى خدمة المتصفح: {type(exc).__name__}")
    response_headers = {k: v for k, v in upstream.headers.items()
                        if k.lower() not in {"connection", "keep-alive", "transfer-encoding", "server"}}
    location = response_headers.get("location")
    browser_base = os.getenv("SHIBL_BROWSER_INTERNAL_URL", "").strip().rstrip("/")
    if browser_base and "://" not in browser_base:
        browser_base = "http://" + browser_base
    if location and browser_base and location.startswith(browser_base):
        response_headers["location"] = location.replace(browser_base, "", 1)
    return StreamingResponse(upstream.aiter_raw(), status_code=upstream.status_code,
                             headers=response_headers, background=BackgroundTask(client.aclose))

@app.websocket("/browser/{path:path}")
async def browser_websocket_proxy(websocket: WebSocket, path: str):
    if not _browser_cookie_valid(websocket.cookies.get(_BROWSER_COOKIE)) or not _browser_configured():
        await websocket.close(code=4401)
        return
    try:
        import websockets
        upstream_url = _browser_upstream(path, websocket.url.query).replace("http://", "ws://", 1).replace("https://", "wss://", 1)
        headers = {"Authorization": _browser_auth_header(),
                   "Origin": websocket.headers.get("origin", "https://localhost")}
        protocols = websocket.headers.get("sec-websocket-protocol", "")
        protocol_list = [x.strip() for x in protocols.split(",") if x.strip()] or None
        async with websockets.connect(upstream_url, additional_headers=headers,
                                      subprotocols=protocol_list, max_size=None,
                                      ping_interval=25, ping_timeout=60, open_timeout=15) as upstream:
            await websocket.accept(subprotocol=upstream.subprotocol)
            async def client_to_upstream():
                while True:
                    message = await websocket.receive()
                    if message.get("type") == "websocket.disconnect":
                        break
                    if message.get("text") is not None:
                        await upstream.send(message["text"])
                    elif message.get("bytes") is not None:
                        await upstream.send(message["bytes"])
            async def upstream_to_client():
                async for message in upstream:
                    if isinstance(message, bytes):
                        await websocket.send_bytes(message)
                    else:
                        await websocket.send_text(message)
            tasks = [asyncio.create_task(client_to_upstream()), asyncio.create_task(upstream_to_client())]
            done, pending = await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
            for task in pending:
                task.cancel()
            await asyncio.gather(*pending, return_exceptions=True)
    except WebSocketDisconnect:
        pass
    except Exception:
        try:
            await websocket.close(code=1011)
        except Exception:
            pass


@app.get("/")
async def root():
    page = Path(__file__).with_name("index.html")
    if not page.is_file():
        raise HTTPException(404, "SHIBL web interface is missing")
    return FileResponse(page, media_type="text/html; charset=utf-8")


@app.get("/shibl-lion-emblem.png")
async def shibl_lion_emblem():
    image_path = Path(__file__).with_name("shibl-lion-emblem.png")
    if not image_path.is_file():
        raise HTTPException(404, "SHIBL lion image is missing")
    return FileResponse(image_path, media_type="image/png", headers={"Cache-Control": "public, max-age=86400"})

@app.get("/health")
async def health():
    return {
        "ok": True,
        "server": APP_NAME,
        "version": VERSION,
    }

# ==================================================
# LEGACY FEEDER: inactive in browser-only mode
# ==================================================

_feeder = PerUser({"task": None, "last_cycle": None, "last_error": None})
_order_log = {}   # user_id -> list of broker-confirmed results (in memory)
_SCAN_FRAMES = (60, 180, 300)
_want = PerUser({"market": None, "frame": None})


_open_pairs = PerUser()
_payouts = PerUser()
_scan_cursor = PerUser({"STANDARD": 0, "OTC": 0})
_MIN_PAYOUT = 80
_busy = PerUser()  # pair -> end of its open trade
_blocked = PerUser()  # pair -> time until which it stays excluded after the platform failed it


def _block(pair, seconds=600):
    import time as _t
    _blocked[pair] = _t.time() + seconds
    for pairs in _open_pairs.values():
        if pair in pairs:
            pairs.remove(pair)


def _tradable(asset):
    """Open on the platform right now, paying at least 70% and not failing."""
    import time as _t
    if _blocked.get(normalize_symbol(asset["symbol"]), 0) > _t.time():
        return False
    return bool(asset.get("is_open")) and (asset.get("payout") or 0) >= _MIN_PAYOUT


_names = PerUser()
_closed_pairs = PerUser()


async def _clock_offset():
    """Platform clock minus phone clock, in seconds."""
    import time as _t
    value = await platform_time()
    return value - _t.time() if value else 0.0


_feed_locks = {}


async def _feed_pair(pair, category, frame):
    async with _feed_locks.setdefault(current_uid.get(), asyncio.Lock()):
        await _load_pair(pair, category, frame)


async def _load_pair(pair, category, frame):
    """Store the closed candles of one pair, once per new candle."""
    import time as _t
    now = _t.time() + await _clock_offset()
    cached = _bridge_market_cache.get((pair, frame))
    if cached and cached["latest_closed_at"] >= now // frame * frame:
        cached["received_at"] = _t.time()
        return
    rows = await get_candles(pair, frame)
    now = _t.time() + await _clock_offset()
    rows = [r for r in rows if r["time"] + frame <= now]  # closed candles only
    if len(rows) < 30 or now - (rows[-1]["time"] + frame) > 3 * frame:
        _block(pair)  # listed but no usable or current candles
        return
    shaped = [{"open": r["open"], "high": r["high"], "low": r["low"],
               "close": r["close"], "timestamp": r["time"], "isOpen": False}
              for r in rows[-200:]]
    try:
        candles = _validate_bridge_candles(shaped)
    except ValueError:
        return
    _bridge_market_cache[(pair, frame)] = {
        "pair": pair, "market": category, "frame": frame, "candles": candles,
        "higher_timeframe_candles": [], "received_at": _t.time(),
        "latest_closed_at": datetime.fromisoformat(candles[-1]["timestamp"]).timestamp() + frame,
        "source": "quotex_pyquotex", "trusted_source": False,
        "price_match_verified": False, "asset_open": True,
    }
    await asyncio.sleep(0.2)  # be gentle with Quotex


async def _feed_focus():
    """The watched pair goes first so its analysis is ready when the candle opens."""
    key, pair = _focus["key"], _focus["pair"]
    if key and pair in _open_pairs.get(key[0], []):
        await _feed_pair(pair, key[0], key[1])


async def _feed_once():
    """Refresh Quotex eligibility continuously and rotate candle scans across all eligible pairs."""
    limit = max(1, min(12, int(os.getenv("SHIBL_SCAN_LIMIT", "12") or 12)))
    categories = ((_want["market"],) if _want["market"] else ("STANDARD", "OTC"))
    for category in categories:
        every = await get_assets(category)

        # Rebuild this market's live catalog every cycle. Closed pairs and payouts below
        # the threshold disappear immediately instead of lingering in a stale cache.
        suffix_is_otc = category == "OTC"
        for old_pair in list(_payouts):
            if old_pair.endswith("_otc") == suffix_is_otc:
                _payouts.pop(old_pair, None)
                _names.pop(old_pair, None)

        _closed_pairs[category] = []
        assets = []
        seen = set()
        for asset in every:
            try:
                pair = normalize_symbol(asset["symbol"])
            except (KeyError, TypeError, ValueError):
                continue
            if pair in seen or pair != asset["symbol"] or not _tradable(asset):
                continue
            seen.add(pair)
            assets.append(asset)
            _names[pair] = asset.get("name") or pair
            _payouts[pair] = int(asset.get("payout") or 0)

        assets.sort(key=lambda a: -(a.get("payout") or 0))
        eligible_pairs = [normalize_symbol(a["symbol"]) for a in assets]
        _open_pairs[category] = eligible_pairs

        # If the focused pair just closed or fell below 70%, stop focusing it now.
        if _focus.get("key") and _focus["key"][0] == category and _focus.get("pair") not in eligible_pairs:
            _focus.update(pair=eligible_pairs[0] if eligible_pairs else None,
                          last=None, missed=0, since=time.time() + await _clock_offset())

        if not assets:
            _scan_cursor[category] = 0
            continue

        # Rotate through the complete eligible catalog so pairs beyond the first batch
        # also receive fresh candles; keep the current focus in the batch when possible.
        cursor = _scan_cursor.get(category, 0) % len(assets)
        batch = assets[cursor:cursor + limit]
        if len(batch) < min(limit, len(assets)):
            batch += assets[:limit - len(batch)]
        _scan_cursor[category] = (cursor + len(batch)) % len(assets)
        focus_key = _focus.get("key")
        focused = _focus.get("pair") if focus_key and focus_key[0] == category else None
        if focused and focused in eligible_pairs and all(normalize_symbol(a["symbol"]) != focused for a in batch):
            batch[-1] = next(a for a in assets if normalize_symbol(a["symbol"]) == focused)

        for asset in batch:
            pair = normalize_symbol(asset["symbol"])
            for frame in (sorted({_want["frame"], 300}) if _want["frame"] else _SCAN_FRAMES):
                try:
                    await _feed_pair(pair, category, frame)
                except Exception as exc:
                    _feeder["last_error"] = type(exc).__name__
        await _feed_focus()


async def _feeder_loop():
    backoff = 2
    failures = 0
    while True:
        try:
            if not connection_status()["connected"]:
                return
            await _feed_once()
            _feeder["last_cycle"] = datetime.now(timezone.utc).isoformat()
            _feeder["last_error"] = None
            backoff, failures = 2, 0
            await asyncio.sleep(1)
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            _feeder["last_error"] = type(exc).__name__
            failures += 1
            if failures >= 3:  # the socket is probably dead: log in again
                failures = 0
                try:
                    await close_client()
                except Exception:
                    pass
            await asyncio.sleep(backoff); backoff = min(120, backoff * 2)


async def _bridge_connect_and_feed(account_type: str):
    ok, msg = await connect_account(account_type)
    verified = bool(ok and connection_status().get("account_verified"))
    connection_state.update({
        "connected": bool(ok), "account_type": normalize_mode_name(account_type),
        "account_ready": verified, "account_verified": verified, "message": msg,
        "last_check": datetime.now(timezone.utc).isoformat(),
    })
    if ok and (_feeder["task"] is None or _feeder["task"].done()):
        _feeder["task"] = asyncio.create_task(_feeder_loop())
    return ok, msg


def normalize_mode_name(value: str) -> str:
    return "REAL" if str(value).strip().upper() in ("REAL", "LIVE") else "PRACTICE"


@app.get("/api/bootstrap")
async def bootstrap(mode: str = "DEMO", authorization: str = Header(default="")):
    """Legacy UI compatibility: confirms server only, never account login."""
    requested = mode.strip().upper()
    if requested not in ("DEMO", "PRACTICE", "LIVE", "REAL"):
        raise HTTPException(400, "Invalid account mode")
    user = user_store.resolve_token(authorization.partition(" ")[2])
    if user:
        current_uid.set(user["id"])
        qc.touch(user["id"])
    if bridge_enabled():
        st = connection_status()
        payload = {
            "ok": True, "connected": True, "server_online": True,
            "bridge_mode": "pyquotex", "bridge_connected": bool(st["connected"]),
            "account_connected": bool(st["connected"]), "synced": False,
            "mode": "DEMO" if requested in ("DEMO", "PRACTICE") else "LIVE",
            "balance": None, "demoBalance": None, "liveBalance": None,
            "accountVerified": bool(st.get("account_verified", False)), "read_only": True,
            "execution_enabled": False,
            "message": st["message"],
        }
        if st["connected"]:
            try:
                payload["platform_time"] = await platform_time()
                acc = await get_account()
                key = "liveBalance" if st.get("account_mode") == "REAL" else "demoBalance"
                payload.update({"balance": acc["balance"], key: acc["balance"], "synced": True,
                                "mode": "LIVE" if st.get("account_mode") == "REAL" else "DEMO"})
            except Exception as exc:
                payload["message"] = "تعذر جلب الرصيد: " + type(exc).__name__
        return payload
    return {
        "ok": True, "connected": True, "server_online": True,
        "bridge_mode": None, "bridge_connected": False,
        "account_connected": False, "synced": False,
        "mode": "DEMO" if requested in ("DEMO", "PRACTICE") else "LIVE",
        "balance": None, "demoBalance": None, "liveBalance": None,
        "accountVerified": False, "read_only": True,
        "execution_enabled": False,
        "message": "خادم شبل التداول يعمل؛ هذا لا يعني أن حساب Quotex متصل."
    }


@app.get("/api/capabilities")
async def capabilities():
    return {
        "ok": True, "version": VERSION, "web_ui": Path(__file__).with_name("index.html").is_file(),
        "users_and_isolation": True, "subscriptions_and_activation_keys": True,
        "owner_private_panel_api": True, "waker_engine": True, "waker_acceptance_score": 69,
        "market_feed": {"provider": None, "configured": False, "status": "disabled", "read_only": True, "quotex_price_match_verified": False},
        "quotex_browser_launch": _browser_configured(), "quotex_embedded_iframe": False,
        "remote_browser_embedded": _browser_configured(),
        "remote_browser_mode": "private_owner_only" if _browser_configured() else "not_configured",
        "quotex_account_bridge": bridge_enabled(), "account_balance_sync": bridge_enabled(),
        "asset_switch": False, "demo_broker_execution": False, "real_broker_execution": False,
        "execution_enabled": False,
        "message": "تسجيل دخول Quotex يتم من نافذة SHIBL فقط؛ مزامنة الحساب والشموع وتنفيذ الصفقات عبر السيرفر معطّلة."
    }


@app.post("/api/trade")
async def legacy_trade_locked(order: dict):
    raise HTTPException(423, "مقفول للحماية: لا يوجد موصل تداول رسمي ومتحقق مع Quotex. لم يتم إرسال أي أمر.")


@app.post("/api/risk")
async def save_risk_settings(settings: dict):
    # Risk values are accepted for UI compatibility only; they do not enable orders.
    return {"ok": True, "saved": False, "read_only": True, "execution_enabled": False}


@app.get("/api/platform-proxy")
async def platform_proxy_disabled():
    raise HTTPException(501, "Quotex cannot be safely proxied or embedded by this server. Open the official platform in its own browser tab.")



@app.get("/api/status", dependencies=[Depends(current_user)])
async def status():
    state = connection_status()
    connected_now = bool(state.get("connected"))

    return {
        **connection_state,
        "connected": connected_now,
        "account_ready": connected_now and bool(connection_state.get("account_ready")),
        "account_verified": bool(connection_state.get("account_verified", False)),
        "account_type": state.get("account_mode"),
        "read_only": state.get("read_only", True),
        "message": state.get("message"),
    }

@app.post("/api/connect", dependencies=[Depends(current_user)])
async def api_connect(data: ConnectRequest):
    """Confirm SHIBL server availability only; never claim Quotex is connected."""
    requested = data.account_type.strip().upper()

    if bridge_enabled():
        mode_name = normalize_mode_name(requested)
        if mode_name == "REAL" and not (real_allowed() and data.confirm_real):
            raise HTTPException(403, "REAL مقفول: يلزم SHIBL_ALLOW_REAL=true على السيرفر وتأكيد صريح من المالك.")
        ok, msg = await _bridge_connect_and_feed(mode_name)
        balance = None
        if ok:
            try:
                balance = (await get_account())["balance"]
            except Exception:
                balance = None
        verified = bool(ok and connection_status().get("account_verified", False))
        return {"ok": True, "success": ok, "server_connected": True, "connected": ok,
                "account_ready": verified, "account_verified": verified, "account_type": mode_name,
                "balance": balance, "message": msg}

    if requested in ("DEMO", "PRACTICE"):
        mode = "PRACTICE"
    elif requested in ("REAL", "LIVE"):
        mode = "REAL"
    else:
        raise HTTPException(400, "Invalid account type")


    message = (
        "SHIBL server is reachable. "
        "Quotex browser bridge is not paired yet."
    )

    connection_state.update({
        "connected": False,
        "account_type": mode,
        "account_ready": False,
        "account_verified": False,
        "message": message,
        "last_check": datetime.now(timezone.utc).isoformat(),
    })

    return {
        "ok": True,
        "success": True,
        "server_connected": True,
        "connected": False,
        "account_ready": False,
        "account_verified": False,
        "account_type": mode,
        "balance": None,
        "message": message,
    }

# ==================================================
# ASSETS
# ==================================================

@app.get("/api/assets", dependencies=[Depends(current_user)])
async def api_assets(market: str = "STANDARD"):
    category = market.strip().upper()
    if not connection_status()["connected"]:
        raise HTTPException(503, "Quotex market feed is not configured")

    try:
        assets = await get_assets(market)
        return {
            "ok": True,
            "market": market.strip().upper(),
            "total": len(assets),
            "open": sum(1 for asset in assets if asset["is_open"]),
            "assets": assets,
        }
    except ValueError as exc:
        raise HTTPException(400, detail=str(exc))
    except Exception as exc:
        raise HTTPException(503, detail=str(exc))


@app.post("/api/market/category")
async def select_market_category(data: MarketCategoryRequest, user: dict = Depends(current_user)):
    market = data.market.strip().upper()
    if market not in ("STANDARD", "OTC"):
        raise HTTPException(400, "Market must be STANDARD or OTC")
    # Selection belongs to this user; never mutate a process-wide market variable.
    user_store.setting_set(user["id"], "market", market)
    user_store.setting_set(user["id"], "selected_asset", None)
    return {
        "ok": True,
        "market": market,
        "message": "Market category saved for this user. Waker selects the best eligible pair.",
    }


@app.post("/api/market/switch")
async def market_switch(data: MarketSwitchRequest, user: dict = Depends(current_user)):
    if not connection_status()["connected"]:
        raise HTTPException(503, "Quotex browser bridge is not connected; platform switching is unavailable")
    if data.period not in ALLOWED_PERIODS:
        raise HTTPException(400, "Invalid candle period")
    market = user_store.setting_get(user["id"], "market", "STANDARD")
    try:
        requested = normalize_symbol(data.asset)
        assets = await get_assets(market)
        match = next((item for item in assets if item["symbol"].lower() == requested.lower()), None)
        if match is None:
            raise HTTPException(400, f"Asset does not belong to this user's selected {market} market")
        if not match["is_open"]:
            raise HTTPException(409, "Selected asset is currently closed")
        result = await switch_asset(requested, data.period)
        user_store.setting_set(user["id"], "selected_asset", requested)
        user_store.setting_set(user["id"], "selected_period", data.period)
        return {"ok": True, "market": market, "asset": requested, "period": data.period,
                "trade_executed": False, "result": result}
    except HTTPException:
        raise
    except ValueError as exc:
        raise HTTPException(400, detail=str(exc))
    except Exception as exc:
        raise HTTPException(503, detail=str(exc))


# ==================================================
# CANDLES
# ==================================================



# ==================================================
# WEBSOCKET MARKET STREAM
# ==================================================

@app.websocket("/ws/market")
async def websocket_market(
    websocket: WebSocket,
    asset: str = DEFAULT_ASSET,
    period: int = DEFAULT_PERIOD
):
    user = user_store.resolve_token(websocket.query_params.get("token", ""))
    if not user:
        await websocket.close(code=4401)
        return
    current_uid.set(user["id"])
    await websocket.accept()

    try:
        while True:
            state = connection_status()

            if not state["connected"]:
                await websocket.send_json({
                    "type": "connection",
                    "connected": False,
                    "error": state["message"],
                })
                await asyncio.sleep(3)
                continue

            try:
                data = await get_candles(asset, period)

                await websocket.send_json({
                    "type": "candles",
                    "connected": True,
                    "source": "Quotex",
                    "asset": asset,
                    "period": period,
                    "timestamp": datetime.now(timezone.utc).isoformat(),
                    "candles": data,
                })

            except Exception as exc:
                await websocket.send_json({
                    "type": "error",
                    "message": str(exc),
                })

            await asyncio.sleep(2)

    except WebSocketDisconnect:
        pass

    except Exception:
        try:
            await websocket.close()
        except Exception:
            pass


@app.get("/api/trade-results")
async def get_trade_results(user: dict = Depends(current_user)):
    if bridge_enabled():
        return {"ok": True, "results": _order_log.get(user["id"], [])[-100:]}
    raise HTTPException(410, "لا توجد صفقات منفذة. نتائج Waker التعليمية منفصلة ومتاحة عبر /api/waker/history.")


# ==================================================
# DEMO / LIVE ORDER
# ==================================================

@app.post("/api/demo/order")
async def demo_order(order: dict, user: dict = Depends(current_user)):
    st = connection_status()
    if bridge_enabled() and st["connected"]:
        if st.get("account_mode") == "REAL" and not real_allowed():
            raise HTTPException(403, "REAL مقفول.")
        try:
            pair = order.get("pair") or ""
            info = await place_order(pair, order.get("direction"), order.get("amount"),
                                     order.get("duration", 60))
        except (ValueError, TypeError) as exc:
            raise HTTPException(400, detail=str(exc))
        except Exception as exc:
            raise HTTPException(502, detail=str(exc))
        record = {"pair": pair, "direction": order.get("direction"), "amount": order.get("amount"),
                  "account": st.get("account_mode"), "broker_order": info, "status": "OPEN"}
        _order_log.setdefault(user["id"], []).append(record)

        async def _settle(rec):
            try:
                res = await check_result(rec["broker_order"], timeout=int(order.get("duration", 60)) + 120)
                rec["status"] = "SETTLED"; rec["broker_result"] = str(res)[:300]
            except Exception as exc:
                rec["status"] = "UNKNOWN"; rec["broker_result"] = type(exc).__name__
        asyncio.create_task(_settle(record))
        return {"ok": True, "sent": True, "account": st.get("account_mode"), "order": record}
    # DEMO is not simulated as a broker fill: only a real authorized broker adapter
    # may acknowledge an order. Until one exists, fail closed and never fabricate fills.
    raise HTTPException(
        status_code=503,
        detail="تنفيذ Quotex DEMO غير مربوط. لم يتم إرسال الصفقة ولم يتم تسجيل نتيجة وهمية.",
        headers={"X-SHIBL-Execution": "disabled", "X-SHIBL-Reason": "broker_adapter_missing"},
    )


@app.post("/api/quotex/login", dependencies=[Depends(current_user)])
async def quotex_login(data: dict):
    if not bridge_enabled():
        raise HTTPException(503, "اضبط SHIBL_QUOTEX_MODE=pyquotex على السيرفر")
    email, password = str(data.get("email", "")).strip(), str(data.get("password", ""))
    if not email or not password:
        raise HTTPException(400, "أدخل الإيميل وكلمة السر")
    ok, msg = await qc.connect_account(current_uid.get(), "PRACTICE", email, password)
    return await _after_login(ok, msg)


@app.post("/api/quotex/pin", dependencies=[Depends(current_user)])
async def quotex_pin(data: dict):
    ok, msg = await qc.submit_pin(current_uid.get(), data.get("pin", ""))
    return await _after_login(ok, msg)


async def _after_login(ok, msg):
    if ok:
        ok, msg = await _bridge_connect_and_feed("PRACTICE")
    return {"ok": True, "connected": ok, "need_pin": msg == "PIN_REQUIRED", "message": msg}



@app.get("/api/owner/chart", dependencies=[Depends(current_user)])
async def owner_chart(pair: str, market: str, period: int = 60):
    """Read-only chart from received bridge candles; never verifies the broker account."""
    import time

    market = market.strip().upper()
    try:
        normalized = normalize_symbol(pair)
    except ValueError:  # nothing chosen yet, or a display name: show an open pair
        normalized = _focus["pair"] or next(iter(_open_pairs.get(market, [])), None)
    if not normalized:
        raise HTTPException(503, "جارٍ جلب أزواج المنصة المفتوحة…")

    if market not in ("STANDARD", "OTC"):
        raise HTTPException(422, "نوع السوق غير صالح")

    if not 1 <= period <= 86400:
        raise HTTPException(422, "الفترة الزمنية غير صالحة")

    item = _bridge_market_cache.get((normalized, period))
    if connection_status()["connected"] and market in _open_pairs:  # keeps a viewed pair fresh
        try:
            await _feed_pair(normalized, market, period)
        except Exception as exc:
            _feeder["last_error"] = f"{type(exc).__name__}: {exc}"
        item = _bridge_market_cache.get((normalized, period))
    if not item:
        raise HTTPException(503, "لا توجد شموع مستلمة لهذا الزوج والفترة من الجسر")

    now = time.time()
    received_age = now - item.get("received_at", 0)
    candle_age = now - item.get("latest_closed_at", 0)

    if received_age < -5 or received_age > _BRIDGE_MAX_AGE_SECONDS:
        raise HTTPException(503, "بيانات الجسر قديمة؛ انتظر وصول بيانات جديدة")

    if candle_age < -5 or candle_age > period + 90:
        raise HTTPException(503, "آخر شمعة قديمة؛ لا يمكن عرضها كبيانات حديثة")

    if item.get("market") != market:
        raise HTTPException(409, "السوق المطلوب لا يطابق سوق بيانات الجسر")

    candles = item.get("candles")
    if not isinstance(candles, list) or not candles:
        raise HTTPException(503, "لا توجد شموع صالحة للعرض")

    live = await live_candle(normalized, period)
    if live:
        candles = candles + [live]
    return {
        "ok": True,
        "pair": normalized,
        "market": market,
        "candles": candles,
        "account_mode": "UNVERIFIED",
        "balance": None,
        "connected": False,
        "account_verified": False,
        "read_only": True,
        "market_data_ready": False,
        "market_data_received_unverified": True,
        "source": item.get("source", "external_bridge"),
    }

_focus = PerUser({"key": None, "pair": None, "last": None, "missed": 0})


_ENTRY_WINDOW = 15  # seconds after a candle opens: full-frame entry
_MIN_SCORE = 75
_MIN_LEFT = 20  # no entry in the last seconds of a candle
_MIN_DURATION = 30  # shortest late entry (OTC only), seconds


async def _in_wick(pair, frame, sig, now):
    """Live price pulled back against the signal, i.e. inside the forming candle's wick."""
    try:
        live = (await get_candles(pair, frame))[-1]
        if live["time"] != now // frame * frame:
            return False
        pull = (live["open"] - live["close"]) if sig["bias"] == "CALL" else (live["close"] - live["open"])
        return pull >= 0.15 * sig["atr"]
    except Exception:
        return False


def _retest(candles, direction):
    """Break of a level, a return to test it, and a close that still holds it."""
    if len(candles) < 30:
        return None, False
    up = str(direction).upper() == "CALL"
    sign = 1 if up else -1
    base, recent = candles[-30:-8], candles[-8:]
    level = max(c["high"] for c in base) if up else min(c["low"] for c in base)
    tol = 0.25 * sum(c["high"] - c["low"] for c in candles[-20:]) / 20
    broke = next((i for i, c in enumerate(recent) if (c["close"] - level) * sign > 0), None)
    if broke is None:
        return level, False
    after = recent[broke + 1:]
    tested = any(((c["low"] if up else c["high"]) - level) * sign <= tol for c in after)
    held = all((c["close"] - level) * sign >= -tol for c in after) and (recent[-1]["close"] - level) * sign > 0
    return level, bool(tested and held)


def _trend(candles, direction):
    """EMA 9/21, RSI 14 and the last closed candle, each judged against the direction."""
    up = str(direction).upper() == "CALL"
    closes = [c["close"] for c in candles]
    def ema(n):
        value = sum(closes[:n]) / n
        for price in closes[n:]:
            value += (price - value) * 2 / (n + 1)
        return value
    moves = [b - a for a, b in zip(closes[-15:], closes[-14:])]
    gain = sum(x for x in moves if x > 0)
    loss = -sum(x for x in moves if x < 0)
    rsi = 100 * gain / (gain + loss) if gain + loss else 50
    last = candles[-1]
    return [
        ["EMA 9/21", (ema(9) > ema(21)) == up, "صاعد" if ema(9) > ema(21) else "هابط"],
        ["RSI 14", 50 <= rsi < 75 if up else 25 < rsi <= 50, str(round(rsi))],
        ["الشمعة اليابانية", (last["close"] > last["open"]) == up and last["close"] != last["open"],
         "خضراء" if last["close"] > last["open"] else "حمراء"],
    ]


def _agree(candles, direction):
    return len(candles) >= 30 and sum(ok for _, ok, _ in _trend(candles, direction)) >= 2


_order_pairs = PerUser()


def _zone(candles, direction):
    """Order block: the last opposite candle before a strong move in our direction."""
    sign = 1 if str(direction).upper() == "CALL" else -1
    recent = candles[-30:]
    body = sum(abs(c["close"] - c["open"]) for c in recent) / max(1, len(recent))
    for i in range(len(recent) - 1, 0, -1):
        move, before = recent[i], recent[i - 1]
        if (move["close"] - move["open"]) * sign >= 1.5 * body and (before["close"] - before["open"]) * sign < 0:
            return before["high"] if sign == 1 else before["low"]
    return None


def _strategies(candles, direction):
    """[name, passed, note, points]; with the engine score they add up to 100."""
    sign = 1 if str(direction).upper() == "CALL" else -1
    closes, last = [c["close"] for c in candles], candles[-1]
    ema, rsi, candle = _trend(candles, direction)
    broke = False
    for k in (1, 2, 3):
        before = candles[-k - 10:-k]
        level = max(c["high"] for c in before) if sign == 1 else min(c["low"] for c in before)
        if (closes[-k] - level) * sign > 0 and (closes[-1] - level) * sign > 0:
            broke = True
    zone, block = _zone(candles, direction), False
    if zone is not None:
        size = sum(c["high"] - c["low"] for c in candles[-20:]) / 20
        near = min(c["low"] for c in candles[-4:]) if sign == 1 else max(c["high"] for c in candles[-4:])
        block = (near - zone) * sign <= 0.5 * size and (last["close"] - zone) * sign > 0
    return [
        ["الترند", ema[1], ema[2], 20],
        ["كسر السعر", broke, "", 20],
        ["أوردر بلوك", block, "", 20],
        ["الشمعة اليابانية", candle[1], candle[2], 10],
        ["RSI", rsi[1], rsi[2], 10],
    ]


def _total(candles, direction, waker):
    if len(candles) < 30 or str(direction).upper() not in ("CALL", "PUT"):
        return 0
    return round(0.2 * float(waker or 0) + sum(p for _, ok, _, p in _strategies(candles, direction) if ok))


_last_checks = PerUser()


_NAMES = {"shibl": "شبل الأساسية", "waker": "Waker Block", "strike": "Lion Strike X"}


def _active():
    """Enabled strategies. Each one judges on its own; they are never mixed."""
    try:
        text = _data_file(f"strategies25_{current_uid.get()}.txt").read_text()
    except OSError:
        return ["shibl"]
    return [k for k in text.split(",") if k in _NAMES]


def _evaluate(key, pair, frame, candles):
    """One strategy on one pair: {'way','score','rows','ok'} or None."""
    try:
        if key == "waker":
            found = waker_block.analyze(candles[-120:])
        elif key == "strike":
            found = _strike(candles)
            return found
        else:
            higher = _bridge_market_cache.get((pair, 300)) if frame < 300 else None
            sig = analyze_waker_block(pair, frame, candles, higher_timeframe_candles=higher["candles"] if higher else None)
            way = str(sig.get("bias")).upper()
            score = _total(candles, way, sig.get("score"))
            found = {"way": way, "score": score,
                     "rows": [["Waker", float(sig.get("score") or 0) >= 70, f'{sig.get("score")}%']] + [c[:3] for c in _strategies(candles, way)]}
        return {**found, "ok": found["score"] >= _MIN_SCORE} if found else None
    except (ValueError, TypeError, KeyError, ZeroDivisionError):
        return None


def _in_time(elapsed, frame, score):
    """Candle start; mid-candle only for a rare, exceptional score."""
    return elapsed <= _ENTRY_WINDOW + 3 or (score >= 90 and elapsed <= frame * 0.5 and frame - elapsed >= _MIN_LEFT)


def _data_file(name):
    folder = Path(os.getenv("SHIBL_DATA_DIR", "./data"))
    folder.mkdir(parents=True, exist_ok=True)
    return folder / name


def _log_trade(row):
    import json
    try:
        with open(_data_file(f"trades_{current_uid.get()}.jsonl"), "a", encoding="utf8") as out:
            out.write(json.dumps({"time": datetime.now().isoformat(timespec="seconds"), **row}, ensure_ascii=False) + "\n")
    except OSError as exc:
        print("LOG ERROR:", repr(exc), flush=True)


def _day_state(change=None):
    """Today's counters for this account type; kept on disk so a restart does not reset them."""
    import json
    key = f'{datetime.now().date()}|{connection_status().get("account_mode")}'
    path = _data_file(f"guard_{current_uid.get()}.json")
    state = json.loads(path.read_text(encoding="utf8")) if path.exists() else {}
    if state.get("key") != key:
        state = {"key": key, "trades": 0, "row": 0, "start": None}
    if change:
        change(state)
        path.write_text(json.dumps(state), encoding="utf8")
    return state


async def _guard():
    """Why trading is stopped for today, or None. Any failure to check stops trading."""
    try:
        state = _day_state()
        if state["row"] >= int(os.getenv("SHIBL_MAX_LOSSES_ROW", "3")):
            return "خسارات متتالية، توقف لليوم"
        if state["trades"] >= int(os.getenv("SHIBL_MAX_TRADES", "20")):
            return "وصلت حد صفقات اليوم"
        balance = float((await get_account())["balance"])
        if state["start"] is None:
            state = _day_state(lambda s: s.update(start=balance))
        limit = float(os.getenv("SHIBL_DAILY_LOSS_PERCENT", "10")) / 100
        if balance <= state["start"] * (1 - limit):
            return "وصلت حد الخسارة اليومي"
        return None
    except Exception as exc:
        print("GUARD ERROR:", repr(exc), flush=True)
        return "تعذر فحص الحماية"


def _adx(candles, n=14):
    tr, up, down = [], [], []
    for a, b in zip(candles, candles[1:]):
        rise, fall = b["high"] - a["high"], a["low"] - b["low"]
        up.append(rise if rise > fall and rise > 0 else 0)
        down.append(fall if fall > rise and fall > 0 else 0)
        tr.append(max(b["high"] - b["low"], abs(b["high"] - a["close"]), abs(b["low"] - a["close"])))
    if len(tr) < 2 * n:
        return 0
    s_tr, s_up, s_down, dx = sum(tr[:n]), sum(up[:n]), sum(down[:n]), []
    for i in range(n, len(tr)):
        s_tr, s_up, s_down = s_tr - s_tr / n + tr[i], s_up - s_up / n + up[i], s_down - s_down / n + down[i]
        total = s_up + s_down
        dx.append(100 * abs(s_up - s_down) / total if total and s_tr else 0)
    value = sum(dx[:n]) / n
    for x in dx[n:]:
        value = (value * (n - 1) + x) / n
    return value


def _filters(pair, frame, direction):
    return []  # v18: ADX and 5m trend switched off
    """Both must pass, whatever the points say."""
    item = _bridge_market_cache.get((pair, frame))
    strength = _adx(item["candles"]) if item else 0
    rows = [["قوة الاتجاه ADX", strength >= 20, str(round(strength))]]
    if frame < 300:
        higher = _bridge_market_cache.get((pair, 300))
        ok = bool(higher) and len(higher["candles"]) >= 30 and _trend(higher["candles"], direction)[0][1]
        rows.append(["ترند 5 دقايق", ok, ""])
    return rows


_strike_used = PerUser()


@app.post("/api/owner/strategy", dependencies=[Depends(current_user)])
async def owner_strategy(data: dict):
    on = set(_active())
    if data.get("name") in _NAMES:
        on = on | {data["name"]} if data.get("on") else on - {data["name"]}
        _data_file(f"strategies25_{current_uid.get()}.txt").write_text(",".join(k for k in _NAMES if k in on))
    return {"active": [k for k in _NAMES if k in on]}


def _ema(values, n):
    out = values[0]
    for v in values[1:]:
        out += (v - out) * 2 / (n + 1)
    return out


def _strike(candles):
    """SHIBL LION STRIKE X on closed 1M candles. All six conditions must agree."""
    if len(candles) < 40:
        return None
    closes = [c["close"] for c in candles]
    last = candles[-1]
    e9, e21 = _ema(closes, 9), _ema(closes, 21)
    moves = [b - a for a, b in zip(closes, closes[1:])]
    gain = sum(max(x, 0) for x in moves[:14]) / 14
    loss = sum(max(-x, 0) for x in moves[:14]) / 14
    for x in moves[14:]:
        gain, loss = (gain * 13 + max(x, 0)) / 14, (loss * 13 + max(-x, 0)) / 14
    rsi = 100 * gain / (gain + loss) if gain + loss else 50
    atr = sum(c["high"] - c["low"] for c in candles[-14:]) / 14
    up = e9 > e21
    sign = 1 if up else -1
    old, recent, tol = candles[-23:-3], candles[-3:], atr * 0.5
    support, resist = min(c["low"] for c in old), max(c["high"] for c in old)
    if up:
        level = (any(c["low"] <= support + tol for c in recent) and last["close"] > support) or \
                (last["close"] > resist and min(c["low"] for c in recent) <= resist + tol)
    else:
        level = (any(c["high"] >= resist - tol for c in recent) and last["close"] < resist) or \
                (last["close"] < support and max(c["high"] for c in recent) >= support - tol)
    spread = last["high"] - last["low"]
    mean = sum(range(10)) / 10
    slope = sum((i - 4.5) * (c - sum(closes[-10:]) / 10) for i, c in enumerate(closes[-10:]))
    rows = [["اتجاه EMA", abs(e9 - e21) > atr * 0.15, "صاعد" if up else "هابط", 25],
            ["موقع السعر", (last["close"] - e9) * sign > 0 and (last["close"] - e21) * sign > 0, "", 15],
            ["RSI", 52 < rsi < 68 if up else 32 < rsi < 48, str(round(rsi)), 15],
            ["دعم ومقاومة", level, "", 25],
            ["تأكيد الشمعة", (last["close"] - last["open"]) * sign > 0 and abs(last["close"] - last["open"]) >= spread * 0.5, "", 20]]
    score = sum(r[3] for r in rows if r[1])
    agree = slope * sign > 0
    rows = [r[:3] for r in rows] + [["التحليل المستقبلي", agree, "صعود" if slope > 0 else "هبوط"]]
    return {"way": "CALL" if up else "PUT", "score": score, "rows": rows, "ok": score >= 75 and rows[0][1] and rows[4][1]}


@app.get("/api/owner/auto/signal", dependencies=[Depends(current_user)])
async def owner_auto_signal(market: str = "OTC", frame: int = 60, pick: str = "", fresh: int = 0):
    """Analyse the 3 strongest pairs on the chosen frame, each strategy on its own."""
    import time
    market = market.upper()
    _want.update(market=market, frame=frame)
    if _focus["key"] != (market, frame):
        _focus.update(key=(market, frame), pair=None, trio=[])
    pairs = _open_pairs.get(market, [])
    now = time.time() + await _clock_offset()
    active = _active()

    async def judge(pair):
        item = _bridge_market_cache.get((pair, frame))
        if not item or item.get("market") != market or not -5 <= now - item["latest_closed_at"] < frame:
            return None
        results = {k: _evaluate(k, pair, frame, item["candles"]) for k in active}
        results = {k: v for k, v in results.items() if v}
        if not results:
            return None
        best = max(results, key=lambda k: (results[k]["ok"], results[k]["score"]))
        return {"pair": pair, "item": item, "results": results, "best": best,
                "score": results[best]["score"], "way": results[best]["way"],
                "ok": results[best]["ok"], "payout": _payouts.get(pair) or 0}

    # refresh the pairs already being watched so they are ready at the candle open
    if connection_status()["connected"]:
        for pair in _focus.get("trio", []):
            item = _bridge_market_cache.get((pair, frame))
            if pair in pairs and (not item or now - item["latest_closed_at"] >= frame):
                try:
                    await asyncio.wait_for(_feed_pair(pair, market, frame), 8)
                except Exception as exc:
                    _feeder["last_error"] = type(exc).__name__
    ranked = [r for r in [await judge(p) for p in pairs] if r]
    ranked.sort(key=lambda r: (r["ok"], r["score"], r["payout"]), reverse=True)
    trio = ranked[:3]
    _focus["trio"] = [r["pair"] for r in trio]

    hit = None
    for r in trio:
        elapsed = now - r["item"]["latest_closed_at"]
        if r["ok"] and _busy.get(r["pair"], 0) <= time.time() and _in_time(elapsed, frame, r["score"]):
            hit = r
            break
    shown = hit or next((r for r in trio if r["pair"] == pick), None) or (trio[0] if trio else None)
    focus = shown["pair"] if shown else (pairs[0] if pairs else None)
    _focus["pair"] = focus

    stopped = await _guard()
    need = stopped or ("" if active else "فعّل استراتيجية واحدة على الأقل")
    signal = None
    if hit and not stopped:
        signal = {"pair": hit["pair"], "bias": hit["way"], "direction": hit["way"], "score": hit["score"],
                  "candle_ts": hit["item"]["latest_closed_at"], "strategy": hit["best"],
                  "strategy_name": _NAMES[hit["best"]]}
    checks, mark, panel = [], None, []
    if shown:
        checks = [[f"{_NAMES[k]} {v['score']}%", v["ok"], v["way"]] for k, v in shown["results"].items()]
        panel = [{"key": k, "name": _NAMES[k], **v} for k, v in shown["results"].items()]
        level = _zone(shown["item"]["candles"], shown["way"])
        if level is not None:
            mark = {"pair": focus, "dir": shown["way"], "level": level, "ok": shown["ok"]}
        _last_checks[focus] = {row[0]: bool(row[1]) for row in shown["results"][shown["best"]]["rows"]}
    if stopped:
        checks.insert(0, ["الحماية", False, stopped])
    cards = [{"pair": r["pair"], "score": r["score"], "bias": r["way"], "payout": r["payout"],
              "strategy": _NAMES[r["best"]]} for r in trio]
    return {"active": active, "panel": panel, "trio": cards, "need": need, "checks": checks,
            "stamp": f'{focus}|{shown["item"]["latest_closed_at"] if shown else 0}',
            "way": shown["way"] if shown else "", "mark": mark, "top": [],
            "next": cards[1] if len(cards) > 1 else None, "signal": signal, "focus": focus,
            "score": shown["score"] if shown else None, "bias": shown["way"] if shown else None,
            "payouts": {p: _payouts.get(p) for p in pairs}, "names": {p: _names.get(p) for p in pairs},
            "pairs": pairs, "scanned": len(pairs), "error": _feeder["last_error"]}


@app.post("/api/owner/auto/result", dependencies=[Depends(current_user)])
async def owner_auto_result(data: dict):
    try:
        wait = int(data.get("duration", 60)) + 120
        profit = await check_result({"id": data.get("id"), "amount": data.get("amount")}, timeout=wait)
        _log_trade({"event": "result", "id": data.get("id"), "profit": profit})
        if profit:
            _day_state(lambda s: s.update(row=s["row"] + 1 if profit < 0 else 0))
        lost = _order_pairs.pop(data.get("id"), None)
        if lost and profit < 0:
            _block(lost, 900)  # drop the losing pair, another one takes its place
        return {"profit": profit}
    except Exception as exc:
        raise HTTPException(502, f"تعذر معرفة نتيجة الصفقة: {type(exc).__name__}")


@app.post("/api/owner/auto/order", dependencies=[Depends(current_user)])
async def owner_auto_order(order: dict):
    mode = connection_status().get("account_mode")
    if order.get("account") != mode:
        raise HTTPException(409, "نوع الحساب في شبل لا يطابق حساب المنصة")
    if mode == "REAL" and not (real_allowed() and order.get("confirm_real") is True):
        raise HTTPException(403, "الحساب الحقيقي يحتاج تأكيد المالك")
    try:
        import time
        frame = int(order.get("duration"))
        if frame not in ALLOWED_PERIODS:
            raise ValueError("فريم التداول غير مدعوم")
        pair = normalize_symbol(order.get("pair"))
        if pair not in _focus.get("trio", []):
            return {"ok": False, "skipped": True}  # not one of the analysed pairs
        category = "OTC" if pair.endswith("_otc") else "STANDARD"
        if not any(_tradable(a) and normalize_symbol(a["symbol"]) == pair for a in await get_assets(category)):
            return {"ok": False, "skipped": True}  # pair is closed
        if _busy.get(pair, 0) > time.time():
            return {"ok": False, "skipped": True}  # never two open trades on one pair
        cached = _bridge_market_cache.get((pair, frame))
        key = order.get("strategy")
        way = str(order.get("direction", "")).upper()
        if not cached or key not in _active():
            return {"ok": False, "skipped": True}
        found = _evaluate(key, pair, frame, cached["candles"])
        if not found or not found["ok"] or found["way"] != way:
            return {"ok": False, "skipped": True}
        if _strike_used.get(pair) == cached["latest_closed_at"]:
            return {"ok": False, "skipped": True}  # one entry per candle
        if await _guard():
            return {"ok": False, "skipped": True}  # daily protection
        before = (await get_account())["balance"]
        elapsed = (time.time() + await _clock_offset()) % frame
        if not _in_time(elapsed, frame, found["score"]):
            return {"ok": False, "skipped": True}  # too late in this candle
        forming = await live_candle(pair, frame)
        price = forming["close"] if forming else cached["candles"][-1]["close"]
        duration = frame  # exactly the frame the owner picked
        _strike_used[pair] = cached["latest_closed_at"]
        print("ORDER SENT:", order.get("pair"), order.get("direction"), duration, flush=True)
        try:
            info = await place_order(order.get("pair"), order.get("direction"), order.get("amount"), duration)
        except (RuntimeError, TimeoutError):  # refused or no answer: this pair is not tradable
            _block(pair, 86400)
            await asyncio.sleep(2)
            if (await get_account())["balance"] < before - float(order.get("amount")) / 2:
                raise  # money left the account: the trade may be open, so stop and check
            return {"ok": False, "skipped": True}  # keep running on another pair
        _busy[pair] = time.time() + duration
        _day_state(lambda s: s.update(trades=s["trades"] + 1))
        _log_trade({"event": "order", "id": info.get("id"), "account": mode, "pair": pair, "direction": order.get("direction"),
                    "amount": order.get("amount"), "duration": duration, "score": order.get("score"), "strategy": key, "checks": _last_checks.get(pair)})
        _order_pairs[info.get("id")] = pair
        return {"ok": True, "before": before, "id": info.get("id"), "duration": duration, "price": price}
    except Exception as exc:
        print("ORDER ERROR:", repr(exc), flush=True)
        raise HTTPException(502, str(exc))


@app.get("/api/account", dependencies=[Depends(current_user)])
async def account():
    if not connection_status()["connected"]:
        raise HTTPException(
            status_code=503,
            detail="Quotex is not connected",
        )

    try:
        return {
            "ok": True,
            **await get_account(),
            "account_verified": False,
        }
    except Exception as exc:
        raise HTTPException(status_code=503, detail=str(exc))


@app.get("/api/candles", dependencies=[Depends(current_user)])
async def candles(
    asset: str = "EURUSD",
    period: int = 60,
    count: int = 100,
):
    if period not in [5, 10, 15, 30, 60, 120, 180, 300, 600, 900, 1800, 3600]:
        raise HTTPException(status_code=400, detail="Invalid candle period")

    if count < 1 or count > 500:
        raise HTTPException(status_code=400, detail="Invalid candle count")

    if not connection_status()["connected"]:
        raise HTTPException(
            status_code=503,
            detail="Market data connection is not available",
        )

    try:
        data = await get_candles(asset, period)

        return {
            "ok": True,
            "asset": asset,
            "period": period,
            "count": min(count, len(data)),
            "candles": data[-count:],
        }
    except Exception as exc:
        raise HTTPException(status_code=503, detail=str(exc))


@app.post("/api/disconnect", dependencies=[Depends(current_user)])
async def disconnect():
    try:
        await close_client()
    finally:
        connection_state.update({
            "connected": False,
            "account_type": None,
            "account_ready": False,
            "account_verified": False,
            "message": "Disconnected",
            "last_check": datetime.now(timezone.utc).isoformat(),
        })

    return {"ok": True, "message": "Disconnected"}


# ==================================================
# WAKER BLOCK ANALYSIS + CLOSED-TRADE LEARNING
# ==================================================
from waker_engine import analyze_waker_block, WAKER_CONFIG
import waker_block

class AnalyzeRequest(BaseModel):
    pair: str
    frame: str = "1M"
    candles: list[dict] = Field(min_length=30, max_length=500)
    higher_timeframe_candles: list[dict] | None = None

def _load_pair_history(pair: str, user_id: int):
    return user_store.learning_history(user_id, pair)



# ==================================================
# AUTHENTICATED EXTERNAL MARKET DATA BRIDGE
# ==================================================

_bridge_market_cache = PerUser(shared=True)
_BRIDGE_MAX_AGE_SECONDS = 120



def _parse_bridge_candle_time(candle):
    from datetime import datetime, timezone

    raw = (
        candle.get("openTime")
        or candle.get("timestamp")
        or candle.get("time")
    )
    if raw is None:
        raise ValueError("Every candle must include openTime or timestamp.")

    try:
        if isinstance(raw, (int, float)) or str(raw).strip().replace(".", "", 1).isdigit():
            stamp = float(raw)
            if stamp > 1_000_000_000_000:
                stamp /= 1000.0
            return datetime.fromtimestamp(stamp, timezone.utc)

        value = str(raw).strip().replace("Z", "+00:00")
        parsed = datetime.fromisoformat(value)
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=timezone.utc)
        return parsed.astimezone(timezone.utc)
    except (ValueError, TypeError, OverflowError):
        raise ValueError("Invalid candle timestamp.")


def _validate_bridge_candles(rows):
    import math

    if not isinstance(rows, list) or not 30 <= len(rows) <= 500:
        raise ValueError("Bridge requires between 30 and 500 candles.")

    clean = []
    seen = set()

    for index, candle in enumerate(rows):
        if not isinstance(candle, dict):
            raise ValueError(f"Invalid candle at index {index}.")

        stamp = _parse_bridge_candle_time(candle)

        is_open = candle.get("isOpen", False)
        if is_open is True or str(is_open).strip().lower() in ("true", "1", "yes"):
            continue

        try:
            o, h, l, c = [
                float(candle[key])
                for key in ("open", "high", "low", "close")
            ]
        except (KeyError, TypeError, ValueError):
            raise ValueError(f"Invalid OHLC values at candle {index}.")

        if not all(math.isfinite(v) for v in (o, h, l, c)):
            raise ValueError(f"Non-finite OHLC value at candle {index}.")

        if h < max(o, c, l) or l > min(o, c, h):
            raise ValueError(f"Inconsistent high/low at candle {index}.")

        stamp_value = stamp.timestamp()
        if stamp_value in seen:
            raise ValueError("Duplicate candle timestamps.")
        seen.add(stamp_value)

        clean.append({
            "open": o,
            "high": h,
            "low": l,
            "close": c,
            "timestamp": stamp.isoformat(),
            "isOpen": False,
        })

    clean.sort(key=lambda item: item["timestamp"])

    if len(clean) < 30:
        raise ValueError("At least 30 closed candles are required.")

    return clean


@app.post("/api/bridge/candles")
async def receive_bridge_candles(
    data: BridgeCandlesRequest,
    x_bridge_key: str = Header(default="")
):
    import time

    expected_key = os.getenv("SHIBL_BRIDGE_KEY", "")
    if not expected_key:
        raise HTTPException(
            status_code=503,
            detail="Market bridge is not configured. Set SHIBL_BRIDGE_KEY first."
        )

    if not hmac.compare_digest(x_bridge_key, expected_key):
        raise HTTPException(status_code=401, detail="Invalid bridge key.")

    try:
        pair = normalize_symbol(data.pair)
        market = data.market.strip().upper()

        if market not in ("STANDARD", "OTC"):
            raise ValueError("Market must be STANDARD or OTC.")

        if (market == "OTC") != pair.endswith("_otc"):
            raise ValueError("Pair does not match selected market category.")

        if data.frame not in ALLOWED_PERIODS:
            raise ValueError("Unsupported candle period.")

        candles = _validate_bridge_candles(data.candles)
        higher = (
            _validate_bridge_candles(data.higher_timeframe_candles)
            if data.higher_timeframe_candles else []
        )

        now = time.time()
        latest_closed_at = (
            datetime.fromisoformat(candles[-1]["timestamp"]).timestamp()
            + data.frame
        )
        candle_age = now - latest_closed_at

        if candle_age < -30:
            raise ValueError("Latest candle timestamp is in the future.")
        if candle_age > _BRIDGE_MAX_AGE_SECONDS:
            raise ValueError("Latest closed candle is stale.")

        key = (pair, data.frame)
        _bridge_market_cache[key] = {
            "pair": pair,
            "market": market,
            "frame": data.frame,
            "candles": candles,
            "higher_timeframe_candles": higher,
            "received_at": now,
            "latest_closed_at": latest_closed_at,
            "source": "external_bridge",
            "trusted_source": False,
            "price_match_verified": False,
            "asset_open": None,
        }

        return {
            "ok": True,
            "accepted": True,
            "pair": pair,
            "market": market,
            "frame": data.frame,
            "candles_received": len(candles),
            "market_data_ready": False,
            "market_data_received_unverified": True,
            "account_connected": False,
            "account_verified": False,
            "read_only": True,
        }

    except (ValueError, TypeError) as exc:
        raise HTTPException(status_code=422, detail=str(exc))


@app.get("/api/bridge/status")
async def market_bridge_status():
    import time

    now = time.time()
    streams = []

    for item in _bridge_market_cache.values():
        latest_closed_at = item.get("latest_closed_at", item["received_at"])
        age = round(now - latest_closed_at, 2)
        fresh = -30 <= age <= _BRIDGE_MAX_AGE_SECONDS

        streams.append({
            "pair": item["pair"],
            "market": item["market"],
            "frame": item["frame"],
            "candles": len(item["candles"]),
            "age_seconds": max(0, int(age)),
            "fresh": fresh,
            "source": item.get("source", "external_bridge"),
            "trusted_source": bool(item.get("trusted_source", False)),
            "price_match_verified": bool(item.get("price_match_verified", False)),
        })

    return {
        "ok": True,
        "bridge_configured": bool(os.getenv("SHIBL_BRIDGE_KEY")),
        "market_data_received": any(x["fresh"] for x in streams),
        "market_data_ready": any(x["fresh"] and x["trusted_source"] and x["price_match_verified"] for x in streams),
        "account_connected": False,
        "account_verified": False,
        "streams": streams,
        "read_only": True,
    }


@app.get("/api/market-feed/status")
async def market_feed_status():
    return {"ok": True, "configured": False, "provider": None,
            "status": "disabled", "message": "مصدر OTCharts غير مستخدم في شبل التداول. يلزم مصدر Quotex موثّق.",
            "price_match_verified": False, "trusted_source": False, "read_only": True,
            "catalog_counts": {"STANDARD": 0, "OTC": 0},
            "quotex_account_connected": False, "execution_enabled": False}


@app.get("/api/market-feed/quotes")
async def market_feed_quotes(market: str = "STANDARD"):
    category = market.strip().upper()
    if category not in ("STANDARD", "OTC"):
        raise HTTPException(400, "Market must be STANDARD or OTC")
    return {"ok": True, "market": category, "quotes": {},
            "source": None, "price_match_verified": False}


@app.get("/api/market-feed/assets")
async def market_feed_assets(market: str = "STANDARD"):
    category = market.strip().upper()
    if category not in ("STANDARD", "OTC"):
        raise HTTPException(400, "Market must be STANDARD or OTC")
    return {"ok": True, "market": category, "assets": [],
            "total": 0, "open": 0, "source": None, "price_match_verified": False}


def _advance_waker_focus(current, last_candle_ts, missed_candles, frame):
    """Advance focus only when a newer, trusted closed candle is available."""
    if current is None:
        return last_candle_ts, int(missed_candles), False
    candle_ts = float(current["candle_ts"])
    missed = int(missed_candles)
    if last_candle_ts is None:
        # Establish a baseline; do not count an already-closed candle as missed.
        return candle_ts, missed, False
    previous = float(last_candle_ts)
    if candle_ts > previous:
        missed += max(1, int((candle_ts - previous) // int(frame)))
        last_candle_ts = candle_ts
    return last_candle_ts, missed, missed >= 3


@app.get("/api/waker/best-live")
async def waker_best_live(market: str = "STANDARD", frame: int = 60, user: dict = Depends(current_user)):
    import time
    category = market.strip().upper()
    if category not in ("STANDARD", "OTC"):
        raise HTTPException(400, "Market must be STANDARD or OTC")
    if frame not in (60, 180, 300):
        raise HTTPException(400, "Waker frame must be 60, 180, or 300 seconds")
    candidates, stale, unverified = [], 0, 0
    for (pair, cached_frame), item in list(_bridge_market_cache.items()):
        if cached_frame != frame or item.get("market") != category:
            continue
        if item.get("trusted_source") is not True or item.get("price_match_verified") is not True:
            unverified += 1
            continue
        if item.get("asset_open") is not True:
            continue
        age = time.time() - item.get("latest_closed_at", 0)
        if age < -30 or age > _BRIDGE_MAX_AGE_SECONDS:
            stale += 1
            continue
        try:
            higher_item = _bridge_market_cache.get((pair, 300)) if frame < 300 else None
            higher_rows = (higher_item.get("candles") if higher_item and
                           higher_item.get("market") == category and
                           higher_item.get("trusted_source") is True and
                           higher_item.get("price_match_verified") is True and
                           higher_item.get("asset_open") is True and
                           -30 <= time.time() - higher_item.get("latest_closed_at", 0) <= _BRIDGE_MAX_AGE_SECONDS else None)
            signal = analyze_waker_block(pair, frame, item["candles"],
                history=_load_pair_history(pair, user["id"]),
                higher_timeframe_candles=higher_rows or item.get("higher_timeframe_candles") or None)
            candidates.append({"signal": signal, "age": round(age, 2), "pair": pair,
                               "candle_ts": item["latest_closed_at"], "source": item.get("source", "bridge")})
        except (ValueError, TypeError):
            continue

    candidates.sort(key=lambda x: (x["signal"].get("score", 0), -x["age"]), reverse=True)
    state = user_store.scan_state(user["id"], category, frame)

    # Once an eligible signal is issued, keep the same pair locked until the user records its outcome.
    if state and state.get("active_signal_id"):
        saved = user_store.get_signal(user["id"], state["active_signal_id"])
        if saved and not saved.get("outcome"):
            live = next((x for x in candidates if x["pair"] == saved["pair"]), None)
            return {"ok": True, "market": category, "frame": frame, "scanned": len(candidates),
                    "source": live["source"] if live else "saved_user_signal",
                    "market_data_age_seconds": live["age"] if live else None,
                    "signal": saved["signal"], "signal_id": saved["signal_id"],
                    "pair_locked": True, "message": "الزوج مقفول لهذا المستخدم حتى تسجيل نتيجة الإشارة.",
                    "read_only": True, "execution_enabled": False}

    locked_pair = state.get("locked_pair") if state else None
    missed = int(state.get("missed_candles", 0)) if state else 0
    last_ts = state.get("last_candle_ts") if state else None
    if locked_pair:
        current = next((x for x in candidates if x["pair"] == locked_pair), None)
        if current is None:
            # Missing/stale/unverified data is not a completed candle. Keep the
            # current focus and wait; never rotate just because the feed paused.
            user_store.save_scan_state(user["id"], category, frame, locked_pair, last_ts, missed, None)
            return {"ok": True, "market": category, "frame": frame, "scanned": len(candidates),
                    "stale": stale, "unverified": unverified, "signal": None,
                    "focused_pair": locked_pair, "missed_candles": missed,
                    "message": f"Waker ما زال يراقب {locked_pair}؛ لا توجد شمعة موثوقة جديدة لاحتسابها. العدّاد ثابت: {missed}/3.",
                    "read_only": True, "execution_enabled": False}

        last_ts, missed, rotate_focus = _advance_waker_focus(current, last_ts, missed, frame)
        if current["signal"].get("userEligible") is True and current["signal"].get("score", 0) >= 69:
            sid = user_store.save_signal(user["id"], current["pair"], category, frame, current["signal"], current["candle_ts"])
            user_store.save_scan_state(user["id"], category, frame, current["pair"], current["candle_ts"], 0, sid)
            return {"ok": True, "market": category, "frame": frame, "scanned": len(candidates),
                    "source": current["source"], "market_data_age_seconds": current["age"],
                    "signal": current["signal"], "signal_id": sid, "pair_locked": True,
                    "read_only": True, "execution_enabled": False}
        if not rotate_focus:
            user_store.save_scan_state(user["id"], category, frame, locked_pair, last_ts, missed, None)
            return {"ok": True, "market": category, "frame": frame, "scanned": len(candidates),
                    "stale": stale, "unverified": unverified, "signal": None,
                    "focused_pair": locked_pair, "missed_candles": missed,
                    "message": f"Waker يركز على {locked_pair}؛ الشموع المكتملة بلا فرصة: {missed}/3.",
                    "read_only": True, "execution_enabled": False}

        # Rotate only after three newer completed, trusted candles without a setup.
        candidates = [x for x in candidates if x["pair"] != locked_pair]
        locked_pair = None
        missed = 0
        last_ts = None

    eligible = [x for x in candidates if x["signal"].get("userEligible") is True and x["signal"].get("score", 0) >= 69]
    if eligible:
        best = eligible[0]
        signal_id = user_store.save_signal(user["id"], best["pair"], category, frame, best["signal"], best["candle_ts"])
        user_store.save_scan_state(user["id"], category, frame, best["pair"], best["candle_ts"], 0, signal_id)
        return {"ok": True, "market": category, "frame": frame, "scanned": len(candidates),
                "stale": stale, "unverified": unverified, "source": best["source"],
                "market_data_age_seconds": best["age"], "signal": best["signal"],
                "signal_id": signal_id, "pair_locked": True,
                "read_only": True, "execution_enabled": False}

    if candidates:
        focus = candidates[0]
        user_store.save_scan_state(user["id"], category, frame, focus["pair"], focus["candle_ts"], 0, None)
        message = f"لا توجد فرصة 69%+ حالياً؛ بدأ التركيز على {focus['pair']} لثلاث شمعات مكتملة قبل الانتقال."
    else:
        message = ("البيانات وصلت، لكن مصدر الأسعار/الوقت غير موثّق مع Quotex؛ أوقف Waker التحليل الحي حمايةً لك." if unverified
                   else "لا توجد شموع حديثة موثوقة متاحة للمسح.")
    return {"ok": True, "market": category, "frame": frame, "scanned": len(candidates),
            "stale": stale, "unverified": unverified, "signal": None, "message": message,
            "verification_required": bool(unverified), "read_only": True, "execution_enabled": False}


@app.get("/api/waker/analyze-live")
async def waker_analyze_live(pair: str, frame: int = 60, user: dict = Depends(current_user)):
    import time

    try:
        normalized = normalize_symbol(pair)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc))

    item = _bridge_market_cache.get((normalized, frame))

    if not item:
        raise HTTPException(
            status_code=404,
            detail="No market candles received for this pair and period."
        )

    if item.get("trusted_source") is not True or item.get("price_match_verified") is not True or item.get("asset_open") is not True:
        raise HTTPException(409, "مصدر الشموع وتطابق الأسعار مع Quotex غير موثّقين؛ التحليل الحي موقوف.")

    age = time.time() - item["latest_closed_at"]
    if age < -30 or age > _BRIDGE_MAX_AGE_SECONDS:
        raise HTTPException(
            status_code=409,
            detail="Market candles are stale. Waiting for fresh data."
        )

    try:
        higher_item = _bridge_market_cache.get((normalized, 300)) if frame < 300 else None
        higher_rows = (higher_item.get("candles") if higher_item and
                       higher_item.get("market") == item.get("market") and
                       higher_item.get("trusted_source") is True and
                       higher_item.get("price_match_verified") is True and
                       higher_item.get("asset_open") is True and
                       -30 <= time.time() - higher_item.get("latest_closed_at", 0) <= _BRIDGE_MAX_AGE_SECONDS else None)
        result = analyze_waker_block(
            normalized,
            frame,
            item["candles"],
            history=_load_pair_history(normalized, user["id"]),
            higher_timeframe_candles=higher_rows or item["higher_timeframe_candles"] or None,
        )
        return {
            "ok": True,
            "source": "Waker Block",
            "market_data_age_seconds": round(age, 2),
            "read_only": True,
            "execution_enabled": False,
            "signal": result,
        }
    except (ValueError, TypeError) as exc:
        raise HTTPException(status_code=422, detail=str(exc))


@app.post("/api/waker/analyze")
async def waker_analyze(data: AnalyzeRequest, user: dict = Depends(current_user)):
    """Analyze candles supplied by the connected market-data bridge; never places an order."""
    pair = data.pair.strip()
    if not pair:
        raise HTTPException(400, "Pair is required")
    try:
        result = analyze_waker_block(
            pair, data.frame, data.candles,
            history=_load_pair_history(pair, user["id"]),
            higher_timeframe_candles=data.higher_timeframe_candles,
        )
        return {"ok": True, "source": "user_supplied_candles", "market_data_verified": False,
                "read_only": True, "execution_enabled": False, "signal": result}
    except (ValueError, TypeError) as exc:
        raise HTTPException(422, detail=str(exc))


@app.post("/api/waker/learning/closed-trade")
async def waker_learning_closed_trade(data: LearningResultRequest, user: dict = Depends(current_user)):
    """Store a result explicitly confirmed by this user; never fabricate trade outcomes."""
    outcome = data.outcome.strip().lower()
    if outcome not in ("win", "loss"):
        raise HTTPException(400, "outcome must be win or loss")
    try:
        result = user_store.close_signal(user["id"], data.signal_id, outcome)
    except ValueError as exc:
        raise HTTPException(409, str(exc))
    if not result:
        raise HTTPException(404, "الإشارة غير موجودة لهذا المستخدم")
    return {"ok": True, **result, "learning_note": "النتيجة مسجلة كتأكيد يدوي من المستخدم وليست نتيجة منصة موثّقة آلياً."}


@app.get("/api/waker/history")
async def waker_history(limit: int = 100, user: dict = Depends(current_user)):
    limit = max(1, min(int(limit), 100))
    return {"ok": True, "history": user_store.learning_records(user["id"], limit),
            "user_scoped": True}


@app.get("/api/waker/config")
async def waker_config():
    return {"ok": True, "config": WAKER_CONFIG, "checks": [
        {"key": key, "label": label, "weight": weight}
        for key, label, weight in __import__("waker_engine").BASE_CHECKS
    ], "execution_enabled": False}


if __name__ == "__main__":
    import uvicorn
    uvicorn.run(app, host="0.0.0.0", port=int(os.getenv("PORT", "8000")))
