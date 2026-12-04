
import os
from datetime import datetime, timezone
from contextlib import asynccontextmanager

from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel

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
async def connect(data: ConnectRequest):
    mode = data.account_type.strip().upper()

    if mode in ("DEMO", "PRACTICE"):
        mode = "PRACTICE"
    elif mode in ("REAL", "LIVE"):
        mode = "REAL"
    else:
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
