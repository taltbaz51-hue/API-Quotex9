
"""
SHIBL - QUOTEX API
Unified ASGI Application
Version: 0.3.2

Run:
uvicorn app:app --host 0.0.0.0 --port $PORT
"""

import logging
import os

from main import app

logging.basicConfig(
    level=os.getenv("LOG_LEVEL", "INFO"),
    format="%(asctime)s %(levelname)s %(name)s: %(message)s"
)

logger = logging.getLogger("SHIBL.APP")

# Export the existing FastAPI application.
# The Quotex client and connection monitor are managed by main.py.
application = app

__all__ = ["app", "application"]


@app.get("/api/server")
async def server_info():
    return {
        "success": True,
        "service": "SHIBL",
        "broker": "Quotex",
        "version": "0.3.2",
        "server": "online",
        "mode": "DEMO_ONLY",
        "endpoints": {
            "health": "/health",
            "status": "/api/status",
            "connect": "/api/connect",
            "assets": "/api/assets",
            "candles": "/api/candles",
            "market_stream": "/ws/market",
            "demo_order": "/api/demo/order",
            "documentation": "/docs"
        }
    }


if __name__ == "__main__":
    import uvicorn

    uvicorn.run(
        "app:app",
        host="0.0.0.0",
        port=int(os.getenv("PORT", "8000")),
        log_level="info"
    )
