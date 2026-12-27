
import asyncio
import logging
import os
import time
from datetime import datetime, timezone
from contextlib import asynccontextmanager
from typing import Optional, Literal

from fastapi import (
    FastAPI, HTTPException, WebSocket,
    WebSocketDisconnect, Query
)
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import HTMLResponse
from pydantic import BaseModel, Field, ConfigDict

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
    log.info("SHIBL API shutting down")


app = FastAPI(
    title=APP_NAME,
    version=VERSION,
    description="SHIBL browser-based Quotex integration API",
    lifespan=lifespan
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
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
        "architecture": "browser-only",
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
        "architecture": "browser-only",
        "supported_accounts": ["PRACTICE", "REAL"],
        "login_location": "Quotex browser",
        "server_login": False,
        "account_verification": False,
        "market_data": False,
        "order_execution": False,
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
    opened = browser_is_open()

    return {
        "success": True,
        "server_running": True,
        "connected": False,
        "account_ready": False,
        "account_verified": False,
        "account_type": None,
        "browser_window_open": opened,
        "last_check": BROWSER_LAST_EVENT,
        "source": "SHIBL browser",
        "login_verified": False,
        "market_data_ready": False,
        "message": (
            "Browser heartbeat received. "
            "Quotex login is NOT verified."
            if opened else
            "Waiting for SHIBL browser heartbeat."
        )
    }


# ==========================================
# CONNECTION
# ==========================================

@app.post("/api/connect")
async def connect(data: ConnectRequest):
    """
    This server does not authenticate with Quotex.
    Never report a successful account connection
    without a verified session.
    """

    raise HTTPException(
        status_code=503,
        detail={
            "success": False,
            "connected": False,
            "account_verified": False,
            "account_type": data.account_type,
            "error": "QUOTEX_SESSION_NOT_CONFIGURED",
            "message": (
                "No verified Quotex session is configured. "
                "Open Quotex through the SHIBL browser."
            ),
            "platform": "/platform"
        }
    )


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

        statusElement.textContent =
            "سيرفر SHIBL متصل - تسجيل Quotex غير متحقق";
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

@app.get("/api/account")
async def account():
    raise HTTPException(
        status_code=503,
        detail={
            "success": False,
            "connected": False,
            "account_verified": False,
            "error": "ACCOUNT_SESSION_UNAVAILABLE",
            "message": (
                "No verified Quotex account session. "
                "Account balance cannot be retrieved."
            )
        }
    )


# ==========================================
# MARKET ASSETS
# ==========================================

@app.get("/api/assets")
async def assets():
    raise HTTPException(
        status_code=503,
        detail={
            "success": False,
            "error": "MARKET_DATA_UNAVAILABLE",
            "message": "A supported market data provider is not configured.",
            "assets": []
        }
    )


# ==========================================
# CANDLES
# ==========================================

@app.get("/api/candles")
async def candles(
    asset: str = Query(min_length=2, max_length=50),
    period: int = Query(default=60, ge=1, le=86400),
    limit: int = Query(default=100, ge=1, le=1000)
):
    raise HTTPException(
        status_code=503,
        detail={
            "success": False,
            "error": "CANDLE_DATA_UNAVAILABLE",
            "asset": asset,
            "period": period,
            "limit": limit,
            "candles": [],
            "message": "Market data provider is not configured."
        }
    )


# ==========================================
# MARKET WEBSOCKET
# ==========================================

@app.websocket("/ws/market")
async def market(websocket: WebSocket):
    await websocket.accept()

    try:
        while True:
            await websocket.send_json({
                "type": "connection",
                "server": APP_NAME,
                "connected": False,
                "market_data_ready": False,
                "account_verified": False,
                "message": "Waiting for a supported market data provider.",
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

@app.post("/api/demo/order")
async def order(data: OrderRequest):

    if data.account_type == "REAL" and not data.confirm_real:
        raise HTTPException(
            status_code=400,
            detail={
                "success": False,
                "error": "REAL_TRADE_CONFIRMATION_REQUIRED",
                "message": "Explicit real-account confirmation is required."
            }
        )

    raise HTTPException(
        status_code=503,
        detail={
            "success": False,
            "order_sent": False,
            "error": "ORDER_EXECUTION_UNAVAILABLE",
            "asset": data.asset,
            "direction": data.direction.upper(),
            "account_type": data.account_type,
            "message": (
                "No verified Quotex trading session or "
                "supported execution bridge is configured. "
                "No order was sent."
            )
        }
    )


# ==========================================
# DISCONNECT
# ==========================================

@app.post("/api/disconnect")
async def disconnect():
    global BROWSER_OPEN
    global BROWSER_LAST_EVENT
    global BROWSER_LAST_HEARTBEAT

    BROWSER_OPEN = False
    BROWSER_LAST_HEARTBEAT = 0
    BROWSER_LAST_EVENT = utc_now()

    return {
        "success": True,
        "connected": False,
        "account_verified": False,
        "browser_window_open": False,
        "message": "SHIBL browser indicator cleared.",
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
