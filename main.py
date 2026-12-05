DEFAULT_ASSET = "EURUSD_otc"
DEFAULT_PERIOD = 60
ALLOWED_PERIODS = [5, 15, 30, 60, 120, 300, 600, 900, 1800, 3600]

import os
from datetime import datetime, timezone
from contextlib import asynccontextmanager

from fastapi import WebSocket, WebSocketDisconnect, FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel, Field

from quotex_client import (
    connect_account,
    get_account,
    get_candles,
    connection_status,
    close_client,
)

APP_NAME = "SHIBL API"
VERSION = "2.2.0"

connection_lock = __import__("asyncio").Lock()

connection_state = {
    "connected": False,
    "account_type": None,
    "account_ready": False,
    "account_verified": False,
    "message": "Not connected",
    "last_check": None,
}


@asynccontextmanager
async def lifespan(app: FastAPI):
    yield
    try:
        await close_client()
    except Exception:
        pass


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


@app.get("/api/status")
async def status():
    state = connection_status()

    return {
        **connection_state,
        "connected": state["connected"],
        "message": state["message"],
        "account_type": state["account_mode"],
    }


@app.post("/api/connect")
async def api_connect(data: ConnectRequest):
    mode = data.account_type.strip().upper()

    if mode in ("DEMO", "PRACTICE"):
        mode = "PRACTICE"
    elif mode in ("REAL", "LIVE"):
        mode = "REAL"
    else:
        raise HTTPException(
            status_code=400,
            detail="Invalid account type"
        )

    import inspect
    params = inspect.signature(connect_quotex).parameters

    if params:
        success = await connect_quotex(mode)
    else:
        success = await connect_quotex()

    return {
        "success": success,
        "connected": connected,
        "account_type": mode,
        "error": connection_error
    }


# ==================================================
# ASSETS
# ==================================================

@app.get("/api/assets")
async def api_assets():

    if not connected or client is None:
        raise HTTPException(
            status_code=503,
            detail="Quotex disconnected"
        )

    try:

        data = await client.get_all_assets()

        if isinstance(data, dict):
            result = list(data.keys())
        elif isinstance(data, list):
            result = data
        else:
            result = []

        return {
            "success": True,
            "source": "Quotex",
            "count": len(result),
            "assets": result
        }

    except Exception as exc:

        raise HTTPException(
            status_code=502,
            detail=str(exc)
        )


# ==================================================
# CANDLES
# ==================================================

@app.get("/api/candles")
async def api_candles(
    asset: str = DEFAULT_ASSET,
    period: int = DEFAULT_PERIOD,
    offset: int = 3600
):
    data = await get_market_candles(
        asset,
        period,
        offset
    )

    return {
        "success": True,
        "source": "Quotex",
        "asset": asset,
        "period": period,
        "count": len(data),
        "timestamp": time.time(),
        "candles": data
    }


# ==================================================
# WEBSOCKET MARKET STREAM
# ==================================================

@app.websocket("/ws/market")
async def websocket_market(
    websocket: WebSocket,
    asset: str = DEFAULT_ASSET,
    period: int = DEFAULT_PERIOD
):

    await websocket.accept()

    try:

        await websocket.send_json({
            "type": "status",
            "connected": connected,
            "source": "Quotex",
            "mode": "DEMO"
        })

        while True:

            if not connected:

                await websocket.send_json({
                    "type": "connection",
                    "connected": False,
                    "error": connection_error
                })

                await asyncio.sleep(3)
                continue

            try:

                data = await get_market_candles(
                    asset,
                    period,
                    3600
                )

                await websocket.send_json({
                    "type": "candles",
                    "connected": True,
                    "source": "Quotex",
                    "asset": asset,
                    "period": period,
                    "timestamp": time.time(),
                    "candles": data
                })

            except HTTPException as exc:

                await websocket.send_json({
                    "type": "error",
                    "code": exc.status_code,
                    "message": exc.detail
                })

            await asyncio.sleep(2)

    except WebSocketDisconnect:
        log.info("WebSocket client disconnected")

    except Exception:
        log.exception("WebSocket error")

    finally:
        log.info("WebSocket closed")


# ==================================================
# DEMO ORDER MODEL
# ==================================================

class DemoOrder(BaseModel):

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

# ==================================================
# TRADE RESULT TRACKER
# ==================================================

trade_results = {}

async def track_trade_result(order_id, duration):
    try:
        result, profit = await client.check_win(
            order_id,
            duration
        )

        trade_results[str(order_id)] = {
            "status": result,
            "profit": float(profit),
            "order_id": str(order_id),
            "completed": True,
            "timestamp": time.time()
        }

        log.info(
            f"SHIBL TRADE RESULT: {order_id} | "
            f"{result} | Profit: {profit}"
        )

    except Exception as e:
        log.exception(
            f"Trade result tracking failed: {order_id}"
        )

        trade_results[str(order_id)] = {
            "status": "pending",
            "profit": None,
            "completed": False,
            "error": str(e)
        }

# ==================================================
# TRADE RESULTS API
# ==================================================

@app.get("/api/trade-results")
async def get_trade_results():

    trades = list(trade_results.values())

    trades.sort(
        key=lambda x: x.get("timestamp", 0),
        reverse=True
    )

    completed = [
        t for t in trades
        if t.get("completed") is True
    ]

    wins = sum(
        1 for t in completed
        if str(t.get("status", "")).lower() in ["win", "won"]
    )

    losses = sum(
        1 for t in completed
        if str(t.get("status", "")).lower() in ["loose", "loss", "lost"]
    )

    total_profit = sum(
        float(t.get("profit") or 0)
        for t in completed
    )

    win_rate = (
        round((wins / len(completed)) * 100, 2)
        if completed else 0
    )

    return {
        "success": True,
        "total": len(trades),
        "completed": len(completed),
        "pending": len(trades) - len(completed),
        "wins": wins,
        "losses": losses,
        "win_rate": win_rate,
        "total_profit": round(total_profit, 2),
        "trades": trades
    } 



# ==================================================
# DEMO / LIVE ORDER
# ==================================================

@app.post("/api/demo/order")
async def demo_order(order: DemoOrder):
    direction = order.direction.upper()

    if direction not in ["CALL", "PUT"]:
        raise HTTPException(
            status_code=400,
            detail="Account type must be PRACTICE or REAL",
        )

    if mode == "REAL" and not data.confirm_real:
        raise HTTPException(
            status_code=400,
            detail="Explicit REAL account confirmation is required",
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

        try:
            ok, message = await connect_account(mode)

            if not ok:
                connection_state["message"] = message
                raise HTTPException(status_code=503, detail=message)

            account_data = await get_account()

            connection_state.update({
                "connected": True,
                "account_type": mode,
                "account_ready": True,
                "account_verified": False,
                "message": (
                    "Connected. Broker account-mode verification "
                    "is not yet independently confirmed."
                ),
                "last_check": datetime.now(timezone.utc).isoformat(),
            })

            return {
                "ok": True,
                "connected": True,
                "account_ready": True,
                "account_verified": False,
                "account_type": mode,
                "balance": account_data["balance"],
                "message": message,
            }

        except HTTPException:
            raise
        except Exception as exc:
            connection_state.update({
                "connected": False,
                "account_ready": False,
                "message": f"{type(exc).__name__}: {exc}",
            })
            raise HTTPException(status_code=503, detail=str(exc))


@app.get("/api/account")
async def account():
    if not connection_state["connected"]:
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


@app.get("/api/candles")
async def candles(
    asset: str = "EURUSD",
    period: int = 60,
    count: int = 100,
):
    if period not in [5, 10, 15, 30, 60, 120, 300, 600]:
        raise HTTPException(status_code=400, detail="Invalid candle period")

    if count < 1 or count > 500:
        raise HTTPException(status_code=400, detail="Invalid candle count")

    if not connection_state["connected"]:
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


@app.post("/api/disconnect")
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


if __name__ == "__main__":
    import uvicorn

    uvicorn.run(
        app,
        host="0.0.0.0",
        port=int(os.getenv("PORT", "8000")),
    )
