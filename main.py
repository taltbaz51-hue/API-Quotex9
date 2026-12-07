import asyncio
import logging
import os
from datetime import datetime, timezone
from contextlib import asynccontextmanager

from fastapi import FastAPI, HTTPException, WebSocket, WebSocketDisconnect
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import HTMLResponse
from pydantic import BaseModel, Field

APP_NAME = "SHIBL API"
VERSION = "2.4.0"

logging.basicConfig(level=logging.INFO)
log = logging.getLogger("shibl")

browser_open = False
browser_last_event = None

@asynccontextmanager
async def lifespan(app: FastAPI):
    yield

app = FastAPI(
    title=APP_NAME,
    version=VERSION,
    lifespan=lifespan
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=False,
    allow_methods=["*"],
    allow_headers=["*"],
)

class BrowserRequest(BaseModel):
    event: str = Field(pattern="^(opened|closed)$")

class OrderRequest(BaseModel):
    asset: str
    direction: str
    amount: float = Field(gt=0, le=10000)
    duration: int = 60
    account_type: str = "PRACTICE"
    confirm_real: bool = False

@app.get("/")
async def root():
    return {
        "name": APP_NAME,
        "version": VERSION,
        "status": "running",
        "architecture": "browser-only"
    }

@app.get("/health")
async def health():
    return {
        "ok": True,
        "server": APP_NAME,
        "version": VERSION
    }

@app.get("/api/info")
async def info():
    return {
        "name": APP_NAME,
        "version": VERSION,
        "architecture": "browser-only",
        "quotex_login": "disabled_on_server",
        "login_location": "SHIBL browser window",
        "order_execution": "disabled"
    }

@app.get("/api/status")
async def status():
    return {
        "connected": False,
        "account_type": None,
        "account_ready": False,
        "account_verified": False,
        "browser_window_open": browser_open,
        "last_check": browser_last_event,
        "source": "SHIBL browser",
        "message": (
            "Quotex browser window opened; "
            "account login is not verified by server."
            if browser_open else
            "Waiting for Quotex browser window."
        )
    }

@app.post("/api/connect")
async def connect_disabled():
    raise HTTPException(
        status_code=410,
        detail="Server login disabled. Sign in through the SHIBL browser window."
    )

@app.post("/api/browser/session")
async def browser_session(data: BrowserRequest):
    global browser_open, browser_last_event

    browser_open = data.event == "opened"
    browser_last_event = datetime.now(
        timezone.utc
    ).isoformat()

    return {
        "success": True,
        "browser_window_open": browser_open,
        "connected": False,
        "account_ready": False,
        "account_verified": False
    }

@app.get("/platform", response_class=HTMLResponse)
async def platform():
    return """
    <!doctype html>
    <html lang="ar" dir="rtl">
    <head>
      <meta charset="utf-8">
      <meta name="viewport"
            content="width=device-width,initial-scale=1">
      <title>SHIBL - Quotex</title>
      <style>
        body {
          margin:0;
          background:#090909;
          color:#e7c76a;
          font-family:Arial;
          min-height:100vh;
          display:grid;
          place-items:center;
        }
        main {
          text-align:center;
          padding:25px;
        }
        a {
          display:inline-block;
          padding:15px 25px;
          background:#d6b45e;
          color:#111;
          border-radius:12px;
          text-decoration:none;
          font-weight:bold;
        }
      </style>
    </head>
    <body>
      <main>
        <h2>SHIBL — منصة Quotex</h2>
        <p>سجّل الدخول يدوياً من منصة Quotex.</p>
        <a href="https://quotex.com/"
           target="_blank"
           rel="noopener noreferrer">
          فتح منصة Quotex
        </a>
        <p>تسجيل الدخول لا يتم من سيرفر SHIBL.</p>
      </main>
    </body>
    </html>
    """

@app.get("/api/account")
async def account():
    raise HTTPException(
        status_code=503,
        detail="No server-side Quotex session."
    )

@app.get("/api/assets")
async def assets():
    raise HTTPException(
        status_code=503,
        detail="Market data bridge is not configured."
    )

@app.get("/api/candles")
async def candles():
    raise HTTPException(
        status_code=503,
        detail="Market data bridge is not configured."
    )

@app.websocket("/ws/market")
async def market(websocket: WebSocket):
    await websocket.accept()
    try:
        while True:
            await websocket.send_json({
                "type": "connection",
                "connected": False,
                "message": "Waiting for supported market data bridge."
            })
            await asyncio.sleep(3)
    except WebSocketDisconnect:
        pass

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
        "trades": []
    }

@app.post("/api/demo/order")
async def order(data: OrderRequest):
    raise HTTPException(
        status_code=501,
        detail="Order execution disabled. No order was sent."
    )

@app.post("/api/disconnect")
async def disconnect():
    global browser_open, browser_last_event

    browser_open = False
    browser_last_event = datetime.now(
        timezone.utc
    ).isoformat()

    return {
        "success": True,
        "connected": False,
        "message": "Browser indicator cleared."
    }

if __name__ == "__main__":
    import uvicorn
    uvicorn.run(
        app,
        host="0.0.0.0",
        port=int(os.getenv("PORT", "8000"))
    )
