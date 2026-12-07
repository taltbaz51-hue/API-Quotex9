
import asyncio
import logging
import os
import time
from contextlib import asynccontextmanager
from datetime import datetime, timezone

from fastapi import FastAPI, HTTPException, WebSocket, WebSocketDisconnect
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel, Field

from quotex_client import (
    close_client,
    connect_account,
    connection_status,
    get_account,
    get_assets,
    get_candles,
    normalize_mode,
)

APP_NAME = "SHIBL API"
VERSION = "2.3.0"

DEFAULT_ASSET = "EURUSD_otc"
DEFAULT_PERIOD = 60

ALLOWED_PERIODS = [
    5, 10, 15, 30, 60, 120,
    300, 600, 900, 1800, 3600
]

logging.basicConfig(
    level=os.getenv("LOG_LEVEL", "INFO")
)

log = logging.getLogger("shibl")

connection_lock = asyncio.Lock()

connection_state = {
    "connected": False,
    "account_type": None,
    "account_ready": False,
    "account_verified": False,
    "message": "Not connected",
    "last_check": None,
}


def sync_connection_state():
    state = connection_status()

    connection_state.update({
        "connected": bool(state.get("connected")),
        "account_type": state.get("account_mode"),
        "account_ready": bool(state.get("connected")),
        "account_verified": bool(state.get("account_verified")),
        "message": state.get("message", "Unknown"),
    })

    return state


@asynccontextmanager
async def lifespan(app: FastAPI):
    yield

    try:
        await close_client()
    except Exception:
        log.exception("Error closing Quotex client")


app = FastAPI(
    title=APP_NAME,
    version=VERSION,
    lifespan=lifespan,
)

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


class OrderRequest(BaseModel):
    asset: str = Field(min_length=1, max_length=50)

    direction: str

    amount: float = Field(
        gt=0,
        le=10000
    )

    duration: int = Field(
        default=60,
        ge=5,
        le=3600
    )

    account_type: str = "PRACTICE"

    confirm_real: bool = False


# ==================================================
# ROOT
# ==================================================

@app.get("/")
async def root():
    return {
        "name": APP_NAME,
        "version": VERSION,
        "status": "running",
        "time": datetime.now(timezone.utc).isoformat(),
    }


@app.get("/health")
async def health():
    return {
        "ok": True,
        "server": APP_NAME,
        "version": VERSION,
    }


@app.get("/api/info")
async def api_info():
    return {
        "name": APP_NAME,
        "version": VERSION,
        "supported_account_types": [
            "PRACTICE",
            "REAL"
        ],
        "market_data": "Quotex candles when connected",
        "order_execution": "Not enabled yet",
    }


# ==================================================
# STATUS
# ==================================================

@app.get("/api/status")
async def api_status():
    state = sync_connection_state()

    return {
        **connection_state,
        "connected": bool(state.get("connected")),
        "account_type": state.get("account_mode"),
        "message": state.get("message"),
        "source": state.get("source", "PyQuotex"),
    }


# ==================================================
# CONNECT ACCOUNT
# ==================================================

@app.post("/api/connect")
async def api_connect(data: ConnectRequest):

    try:
        mode = normalize_mode(data.account_type)

    except ValueError as exc:
        raise HTTPException(
            status_code=400,
            detail=str(exc)
        )

    if mode == "REAL" and not data.confirm_real:
        raise HTTPException(
            status_code=400,
            detail="Explicit confirmation is required before connecting to a REAL account."
        )

    async with connection_lock:

        connection_state.update({
            "connected": False,
            "account_type": mode,
            "account_ready": False,
            "account_verified": False,
            "message": "Connecting to Quotex...",
            "last_check": datetime.now(timezone.utc).isoformat(),
        })

        ok, message = await connect_account(mode)

        if not ok:

            sync_connection_state()

            connection_state.update({
                "connected": False,
                "account_ready": False,
                "account_verified": False,
                "message": message,
                "last_check": datetime.now(timezone.utc).isoformat(),
            })

            raise HTTPException(
                status_code=503,
                detail=message
            )

        try:
            account_data = await get_account()

        except Exception as exc:

            await close_client()

            sync_connection_state()

            raise HTTPException(
                status_code=503,
                detail=f"Account verification failed: {exc}"
            )

        connection_state.update({
            "connected": True,
            "account_type": mode,
            "account_ready": True,
            "account_verified": True,
            "message": message,
            "last_check": datetime.now(timezone.utc).isoformat(),
        })

        return {
            "success": True,
            "connected": True,
            "account_ready": True,
            "account_verified": True,
            "account_type": mode,
            "balance": account_data["balance"],
            "message": message,
        }


# ==================================================
# ACCOUNT
# ==================================================

@app.get("/api/account")
async def api_account():

    state = sync_connection_state()

    if not state.get("connected"):
        raise HTTPException(
            status_code=503,
            detail="Quotex is not connected."
        )

    try:
        account_data = await get_account()

        return {
            "success": True,
            **account_data
        }

    except Exception as exc:

        raise HTTPException(
            status_code=503,
            detail=str(exc)
        )


# ==================================================
# ASSETS
# ==================================================

@app.get("/api/assets")
async def api_assets():

    state = sync_connection_state()

    if not state.get("connected"):
        raise HTTPException(
            status_code=503,
            detail="Quotex is not connected."
        )

    try:
        assets = await get_assets()

        return {
            "success": True,
            "source": "Quotex",
            "count": len(assets),
            "assets": assets,
        }

    except Exception as exc:
        log.exception("Could not load Quotex assets")
        raise HTTPException(
            status_code=502,
            detail=f"Could not load assets: {exc}"
        )


# ==================================================
# CANDLES
# ==================================================

@app.get("/api/candles")
async def api_candles(
    asset: str = DEFAULT_ASSET,
    period: int = DEFAULT_PERIOD,
    count: int = 100,
):

    if period not in ALLOWED_PERIODS:
        raise HTTPException(
            status_code=400,
            detail="Invalid candle period."
        )

    if count < 1 or count > 500:
        raise HTTPException(
            status_code=400,
            detail="Count must be between 1 and 500."
        )

    state = sync_connection_state()

    if not state.get("connected"):
        raise HTTPException(
            status_code=503,
            detail="Quotex is not connected."
        )

    try:

        candles = await get_candles(
            asset,
            period
        )

        selected = candles[-count:]

        return {
            "success": True,
            "source": "Quotex",
            "asset": asset,
            "period": period,
            "count": len(selected),
            "timestamp": time.time(),
            "candles": selected,
        }

    except Exception as exc:

        raise HTTPException(
            status_code=502,
            detail=f"Could not load candles: {exc}"
        )


# ==================================================
# MARKET WEBSOCKET
# ==================================================

@app.websocket("/ws/market")
async def websocket_market(
    websocket: WebSocket,
    asset: str = DEFAULT_ASSET,
    period: int = DEFAULT_PERIOD,
):

    await websocket.accept()

    if period not in ALLOWED_PERIODS:

        await websocket.send_json({
            "type": "error",
            "message": "Invalid candle period."
        })

        await websocket.close(code=1008)
        return

    try:

        while True:

            state = sync_connection_state()

            if not state.get("connected"):

                await websocket.send_json({
                    "type": "connection",
                    "connected": False,
                    "message": state.get(
                        "message",
                        "Quotex disconnected"
                    ),
                })

                await asyncio.sleep(3)
                continue

            try:

                candles = await get_candles(
                    asset,
                    period
                )

                await websocket.send_json({
                    "type": "candles",
                    "connected": True,
                    "source": "Quotex",
                    "account_type": state.get("account_mode"),
                    "asset": asset,
                    "period": period,
                    "timestamp": time.time(),
                    "candles": candles,
                })

            except Exception as exc:

                await websocket.send_json({
                    "type": "error",
                    "message": str(exc)
                })

            await asyncio.sleep(2)

    except WebSocketDisconnect:

        log.info("Market WebSocket disconnected")

    except Exception:

        log.exception("Market WebSocket failed")

        try:
            await websocket.close(code=1011)
        except Exception:
            pass


# ==================================================
# TRADE RESULTS
# ==================================================

@app.get("/api/trade-results")
async def api_trade_results():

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
    }


# ==================================================
# ORDER
# ==================================================

@app.post("/api/demo/order")
async def api_order(order: OrderRequest):

    try:
        requested_mode = normalize_mode(
            order.account_type
        )

    except ValueError as exc:

        raise HTTPException(
            status_code=400,
            detail=str(exc)
        )

    direction = order.direction.strip().upper()

    if direction not in ("CALL", "PUT"):

        raise HTTPException(
            status_code=400,
            detail="Direction must be CALL or PUT."
        )

    if requested_mode == "REAL" and not order.confirm_real:

        raise HTTPException(
            status_code=400,
            detail="Explicit confirmation is required for a REAL order."
        )

    state = sync_connection_state()

    if (
        not state.get("connected")
        or state.get("account_mode") != requested_mode
    ):

        raise HTTPException(
            status_code=409,
            detail="Connected account does not match the requested account type."
        )

    # Fail-safe:
    # The current adapter does not yet implement a verified order method.
    # No order is sent to Quotex.

    raise HTTPException(
        status_code=501,
        detail="Order execution is not implemented in this build. No order was sent to Quotex."
    )


# ==================================================
# DISCONNECT
# ==================================================

@app.post("/api/disconnect")
async def api_disconnect():

    async with connection_lock:

        await close_client()

        connection_state.update({
            "connected": False,
            "account_type": None,
            "account_ready": False,
            "account_verified": False,
            "message": "Disconnected",
            "last_check": datetime.now(timezone.utc).isoformat(),
        })

    return {
        "success": True,
        "message": "Disconnected"
    }


# ==================================================
# START SERVER
# ==================================================

if __name__ == "__main__":

    import uvicorn

    uvicorn.run(
        app,
        host="0.0.0.0",
        port=int(os.getenv("PORT", "8000")),
    )


# ==================================================
# QUOTEX PLATFORM DISPLAY TEST
# ==================================================
from fastapi.responses import HTMLResponse

@app.get("/platform", response_class=HTMLResponse)
async def platform_view():
    return HTMLResponse("""
    <!doctype html>
    <html lang="ar">
    <head>
      <meta charset="utf-8">
      <meta name="viewport"
            content="width=device-width,initial-scale=1">
      <title>SHIBL - Quotex</title>
      <style>
        html,body { margin:0; width:100%; height:100%;
          background:#000; color:#e7c76a; font-family:Arial; }
        iframe { width:100%; height:100%; border:0; }
        #msg { padding:12px; text-align:center; }
      </style>
    </head>
    <body>
      <div id="msg">جاري اختبار عرض منصة Quotex...</div>
      <iframe src="https://quotex.com/"
        title="Quotex platform"
        allow="fullscreen; clipboard-read; clipboard-write">
      </iframe>
    </body>
    </html>
    """)

