
import os
import asyncio
from datetime import datetime, timezone
from contextlib import asynccontextmanager

from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel

APP_NAME = "SHIBL API"
VERSION = "2.1.0"

# Connection configuration
QUOTEX_EMAIL = os.getenv("QUOTEX_EMAIL", "")
QUOTEX_PASSWORD = os.getenv("QUOTEX_PASSWORD", "")
QUOTEX_SSID = os.getenv("QUOTEX_SSID", "")

connection_state = {
    "connected": False,
    "account_type": None,
    "email": None,
    "last_check": None,
    "message": "Not connected"
}

client = None
connection_lock = asyncio.Lock()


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


class ConnectRequest(BaseModel):
    account_type: str = "PRACTICE"


@app.get("/")
async def root():
    return {
        "name": APP_NAME,
        "version": VERSION,
        "status": "running",
        "time": datetime.now(timezone.utc).isoformat()
    }


@app.get("/health")
async def health():
    return {
        "ok": True,
        "server": APP_NAME,
        "version": VERSION
    }


@app.get("/api/status")
async def status():
    return connection_state


@app.post("/api/connect")
async def connect(data: ConnectRequest):
    global client

    account_type = data.account_type.upper()

    if account_type not in ["PRACTICE", "REAL"]:
        raise HTTPException(
            status_code=400,
            detail="Account type must be PRACTICE or REAL"
        )

    if not QUOTEX_EMAIL or not QUOTEX_PASSWORD:
        raise HTTPException(
            status_code=400,
            detail="Quotex credentials are missing from environment variables"
        )

    if not QUOTEX_SSID:
        raise HTTPException(
            status_code=400,
            detail="QUOTEX_SSID is required for the configured session login"
        )

    async with connection_lock:
        connection_state.update({
            "connected": False,
            "account_type": account_type,
            "email": QUOTEX_EMAIL,
            "last_check": datetime.now(timezone.utc).isoformat(),
            "message": "Credentials received; Quotex adapter not configured"
        })

    raise HTTPException(
        status_code=501,
        detail="Quotex adapter must be configured and tested before connecting"
    )


@app.get("/api/account")
async def account():
    if not connection_state["connected"]:
        raise HTTPException(
            status_code=503,
            detail="Quotex is not connected"
        )

    raise HTTPException(
        status_code=501,
        detail="Account adapter is not configured"
    )


@app.get("/api/candles")
async def candles(
    asset: str = "EURUSD",
    period: int = 60,
    count: int = 100
):
    if period not in [5, 10, 15, 30, 60, 120, 300, 600]:
        raise HTTPException(status_code=400, detail="Invalid candle period")

    if count < 1 or count > 500:
        raise HTTPException(status_code=400, detail="Invalid candle count")

    if not connection_state["connected"]:
        raise HTTPException(
            status_code=503,
            detail="Market data connection is not available"
        )

    raise HTTPException(
        status_code=501,
        detail="Live candle adapter is not configured"
    )


@app.post("/api/disconnect")
async def disconnect():
    global client

    async with connection_lock:
        connection_state.update({
            "connected": False,
            "account_type": None,
            "email": None,
            "last_check": datetime.now(timezone.utc).isoformat(),
            "message": "Disconnected"
        })
        client = None

    return {"ok": True, "message": "Disconnected"}


if __name__ == "__main__":
    import uvicorn

    uvicorn.run(
        app,
        host="0.0.0.0",
        port=int(os.getenv("PORT", "8000"))
    )
