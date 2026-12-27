
import asyncio
import logging
import os
import time
from datetime import datetime, timezone
from contextlib import asynccontextmanager
from typing import Optional, Literal
import secrets

from dotenv import load_dotenv

from fastapi import (
    FastAPI, HTTPException, WebSocket,
    WebSocketDisconnect, Query, Request, Depends
)
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import HTMLResponse
from pydantic import BaseModel, Field, ConfigDict

import quotex_client as qx

load_dotenv()

API_KEY = os.getenv("SHIBL_API_KEY", "")
CORS_ORIGINS = [
    o.strip() for o in os.getenv("CORS_ORIGINS", "").split(",") if o.strip()
]
MIN_STAKE = float(os.getenv("MIN_STAKE", "1"))
MAX_STAKE = float(os.getenv("MAX_STAKE", "5"))


def is_allowed(client, key):
    """With SHIBL_API_KEY set: require it. Without: this device only."""
    if API_KEY:
        return secrets.compare_digest(key.encode(), API_KEY.encode())
    return client is not None and client.host in ("127.0.0.1", "::1")


def require_access(request: Request):
    header = request.headers.get("authorization", "")
    if not is_allowed(request.client, header.removeprefix("Bearer ")):
        raise HTTPException(status_code=401, detail={"error": "UNAUTHORIZED"})


PROTECTED = [Depends(require_access)]


def fail(code, error, message, **extra):
    raise HTTPException(
        status_code=code,
        detail={"success": False, "error": error, "message": message, **extra},
    )

# ==========================================
# SHIBL API - VERSION 2.5.0
# ==========================================

APP_NAME = "SHIBL API"
VERSION = "2.5.0"

logging.basicConfig(level=logging.INFO)
log = logging.getLogger("shibl")

START_TIME = time.time()
BROWSER_LAST_EVENT = None
BROWSER_LAST_HEARTBEAT = 0.0
BROWSER_OPEN = False

# Browser indicator expires after 90 seconds
BROWSER_TIMEOUT = 90


def utc_now():
    return datetime.now(timezone.utc).isoformat()


def browser_is_open():
    global BROWSER_OPEN

    if not BROWSER_OPEN:
        return False

    if time.time() - BROWSER_LAST_HEARTBEAT > BROWSER_TIMEOUT:
        BROWSER_OPEN = False
        return False

    return True


@asynccontextmanager
async def lifespan(app: FastAPI):
    log.info("SHIBL API v%s starting", VERSION)
    yield
    await qx.close_client()
    log.info("SHIBL API shutting down")


app = FastAPI(
    title=APP_NAME,
    version=VERSION,
    description="SHIBL browser-based Quotex integration API",
    lifespan=lifespan
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=CORS_ORIGINS,
    allow_origin_regex=r"https?://(localhost|127\.0\.0\.1)(:\d+)?",
    allow_credentials=False,
    allow_methods=["GET", "POST", "OPTIONS"],
    allow_headers=["*"],
)


# ==========================================
# REQUEST MODELS
# ==========================================

class BrowserRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    event: Literal["opened", "closed"]


class ConnectRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    account_type: Literal["PRACTICE", "REAL"] = "PRACTICE"


class OrderRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    asset: str = Field(min_length=2, max_length=50)
    direction: Literal["call", "put", "CALL", "PUT"]
    amount: float = Field(gt=0, le=10000)
    duration: int = Field(default=60, ge=5, le=86400)
    account_type: Literal["PRACTICE", "REAL"] = "PRACTICE"
    confirm_real: bool = False


# ==========================================
# ROOT AND HEALTH
# ==========================================

@app.get("/")
async def root():
    return {
        "name": APP_NAME,
        "version": VERSION,
        "status": "running",
        "architecture": "pyquotex",
        "api": "/docs",
        "health": "/health"
    }


@app.get("/health")
async def health():
    return {
        "ok": True,
        "status": "healthy",
        "server": APP_NAME,
        "version": VERSION,
        "uptime_seconds": round(time.time() - START_TIME, 2),
        "timestamp": utc_now()
    }


@app.get("/api/info")
async def info():
    return {
        "name": APP_NAME,
        "version": VERSION,
        "architecture": "pyquotex",
        "supported_accounts": ["PRACTICE", "REAL"],
        "login_location": "server environment",
        "server_login": True,
        "account_verification": True,
        "market_data": True,
        "order_execution": "PRACTICE_ONLY",
        "endpoints": {
            "status": "/api/status",
            "connect": "/api/connect",
            "account": "/api/account",
            "assets": "/api/assets",
            "candles": "/api/candles",
            "market_socket": "/ws/market",
            "platform": "/platform"
        }
    }


# ==========================================
# STATUS
# ==========================================

@app.get("/api/status")
async def status():
    state = qx.connection_status()
    state.pop("balance", None)  # balance only via /api/account

    return {
        **state,
        "success": True,
        "server_running": True,
        "account_ready": state["account_verified"],
        "account_type": state["account_mode"],
        "login_verified": state["account_verified"],
        "market_data_ready": state["connected"],
        "browser_window_open": browser_is_open(),
        "last_check": BROWSER_LAST_EVENT,
    }


# ==========================================
# CONNECTION
# ==========================================

@app.post("/api/connect", dependencies=PROTECTED)
async def connect(data: ConnectRequest):
    ok, message = await qx.connect_account(data.account_type)

    if not ok:
        fail(503, "QUOTEX_CONNECTION_FAILED", message, connected=False)

    return {"success": True, **qx.connection_status()}


# ==========================================
# BROWSER SESSION
# ==========================================

@app.post("/api/browser/session")
async def browser_session(data: BrowserRequest):
    global BROWSER_OPEN
    global BROWSER_LAST_EVENT
    global BROWSER_LAST_HEARTBEAT

    BROWSER_LAST_EVENT = utc_now()
    BROWSER_LAST_HEARTBEAT = time.time()

    if data.event == "opened":
        BROWSER_OPEN = True
    else:
        BROWSER_OPEN = False

    log.info("Browser event: %s", data.event)

    return {
        "success": True,
        "event": data.event,
        "browser_window_open": BROWSER_OPEN,
        "connected": False,
        "account_verified": False,
        "timestamp": BROWSER_LAST_EVENT
    }


# ==========================================
# QUOTEX PLATFORM PAGE
# ==========================================

@app.get("/platform", response_class=HTMLResponse)
async def platform():
    return """
<!DOCTYPE html>
<html lang="ar" dir="rtl">
<head>
<meta charset="UTF-8">
<meta name="viewport"
 content="width=device-width, initial-scale=1">
<title>SHIBL - Quotex</title>

<style>
* { box-sizing: border-box; }

body {
    margin: 0;
    min-height: 100vh;
    background: #090909;
    color: #e7c76a;
    font-family: Arial, sans-serif;
    display: grid;
    place-items: center;
}

main {
    width: 90%;
    max-width: 430px;
    text-align: center;
    padding: 30px 20px;
    border: 1px solid #705c2c;
    border-radius: 18px;
    background: #111;
}

h1 { color: #e7c76a; }

p {
    color: #ddd;
    line-height: 1.8;
}

a {
    display: block;
    margin: 20px auto;
    padding: 16px;
    border-radius: 12px;
    background: #d6b45e;
    color: #111;
    text-decoration: none;
    font-weight: bold;
}

.status {
    font-size: 13px;
    color: #aaa;
    margin-top: 20px;
}
</style>
</head>

<body>
<main>
    <h1>SHIBL</h1>
    <h3>منصة Quotex</h3>

    <p>
      افتح منصة Quotex وسجّل الدخول بنفسك.
    </p>

    <a href="https://quotex.com/"
       target="_blank"
       rel="noopener noreferrer">
       فتح منصة Quotex
    </a>

    <p>
      افتح حسابك التجريبي أو الحقيقي داخل المنصة.
    </p>

    <div class="status" id="status">
      جارٍ الاتصال بسيرفر SHIBL...
    </div>
</main>

<script>
const statusElement = document.getElementById("status");

async function heartbeat() {
    try {
        const response = await fetch(
            "/api/browser/session",
            {
                method: "POST",
                headers: {
                    "Content-Type": "application/json"
                },
                body: JSON.stringify({
                    event: "opened"
                })
            }
        );

        if (!response.ok) {
            throw new Error("Server error");
        }

        const state = await (await fetch("/api/status")).json();
        statusElement.textContent = state.account_verified
            ? "شبل متصل بـ Quotex - " + state.account_type
            : "سيرفر SHIBL يعمل - حساب Quotex غير متصل";
    } catch (error) {
        statusElement.textContent =
            "تعذر الاتصال بسيرفر SHIBL";
    }
}

heartbeat();
setInterval(heartbeat, 20000);
</script>
</body>
</html>
"""


# ==========================================
# ACCOUNT
# ==========================================

@app.get("/api/account", dependencies=PROTECTED)
async def account():
    try:
        return {"success": True, **await qx.get_account()}
    except Exception as exc:
        fail(503, "ACCOUNT_UNAVAILABLE", str(exc) or type(exc).__name__)


# ==========================================
# MARKET ASSETS
# ==========================================

@app.get("/api/assets", dependencies=PROTECTED)
async def assets():
    try:
        return {"success": True, "assets": await qx.get_assets()}
    except Exception as exc:
        fail(503, "MARKET_DATA_UNAVAILABLE", str(exc) or type(exc).__name__)


# ==========================================
# CANDLES
# ==========================================

@app.get("/api/candles", dependencies=PROTECTED)
async def candles(
    asset: str = Query(min_length=2, max_length=50),
    period: int = Query(default=60, ge=1, le=86400),
    limit: int = Query(default=100, ge=1, le=500)
):
    try:
        data = await qx.get_candles(asset, period, limit)
    except ValueError as exc:
        fail(400, "BAD_REQUEST", str(exc))
    except Exception as exc:
        fail(503, "CANDLE_DATA_UNAVAILABLE", str(exc) or type(exc).__name__)

    return {"success": True, "asset": asset, "period": period, "candles": data}


# ==========================================
# MARKET WEBSOCKET
# ==========================================

@app.websocket("/ws/market")
async def market(websocket: WebSocket):
    header = websocket.headers.get("authorization", "")
    key = websocket.query_params.get("key") or header.removeprefix("Bearer ")

    if not is_allowed(websocket.client, key):
        await websocket.close(code=1008)
        return

    await websocket.accept()

    try:
        while True:
            state = qx.connection_status()
            await websocket.send_json({
                "type": "connection",
                "server": APP_NAME,
                "connected": state["connected"],
                "market_data_ready": state["connected"],
                "account_verified": state["account_verified"],
                "account_type": state["account_mode"],
                "message": state["message"],
                "timestamp": utc_now()
            })

            await asyncio.sleep(5)

    except WebSocketDisconnect:
        log.info("Market WebSocket disconnected")

    except Exception as exc:
        log.warning("WebSocket error: %s", exc)


# ==========================================
# TRADE RESULTS
# ==========================================

@app.get("/api/trade-results")
async def trade_results():
    return {
        "success": True,
        "total": 0,
        "completed": 0,
        "pending": 0,
        "wins": 0,
        "losses": 0,
        "win_rate": 0,
        "total_profit": 0,
        "trades": [],
        "message": "No verified trade execution source configured."
    }


# ==========================================
# ORDER EXECUTION
# ==========================================

@app.post("/api/demo/order", dependencies=PROTECTED)
async def order(data: OrderRequest):

    if data.account_type != "PRACTICE":
        fail(403, "REAL_ORDERS_DISABLED",
             "Orders are PRACTICE only. No order was sent.", order_sent=False)

    if not MIN_STAKE <= data.amount <= MAX_STAKE:
        fail(400, "INVALID_STAKE",
             f"Amount must be {MIN_STAKE}-{MAX_STAKE}.", order_sent=False)

    try:
        ok, result = await qx.place_demo_order(
            data.asset, data.direction.lower(), data.amount, data.duration
        )
    except asyncio.TimeoutError:
        fail(504, "ORDER_STATUS_UNKNOWN",
             "No reply. Check Quotex before trying again.", order_sent=None)
    except Exception as exc:
        fail(503, "ORDER_FAILED", str(exc) or type(exc).__name__,
             order_sent=None)

    if not ok:
        fail(502, "ORDER_REJECTED", str(result), order_sent=False)

    return {"success": True, "order_sent": True, "order": result}


# ==========================================
# DISCONNECT
# ==========================================

@app.post("/api/disconnect", dependencies=PROTECTED)
async def disconnect():
    global BROWSER_OPEN
    global BROWSER_LAST_EVENT
    global BROWSER_LAST_HEARTBEAT

    await qx.close_client()
    BROWSER_OPEN = False
    BROWSER_LAST_HEARTBEAT = 0
    BROWSER_LAST_EVENT = utc_now()

    return {
        "success": True,
        "connected": False,
        "account_verified": False,
        "browser_window_open": False,
        "message": "Disconnected.",
        "timestamp": BROWSER_LAST_EVENT
    }


# ==========================================
# SERVER START
# ==========================================

if __name__ == "__main__":
    import uvicorn

    uvicorn.run(
        app,
        host="0.0.0.0",
        port=int(os.getenv("PORT", "8000"))
    )
