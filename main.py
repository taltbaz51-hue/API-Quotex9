import asyncio
import json
import os
from typing import Dict, List, Set

import websockets
from fastapi import FastAPI, Request, WebSocket, WebSocketDisconnect
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import HTMLResponse
from pydantic import BaseModel

app = FastAPI(title="Oscar MF AI — Execution Server")

ALLOWED_ORIGIN = os.getenv("ALLOWED_ORIGIN", "*").strip() or "*"
app.add_middleware(
    CORSMiddleware,
    allow_origins=[ALLOWED_ORIGIN] if ALLOWED_ORIGIN != "*" else ["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

DERIV_APP_ID = os.getenv("DERIV_APP_ID", "1089").strip()
BROKER_DEMO_TOKEN = os.getenv("BROKER_DEMO_TOKEN", "").strip()
BROKER_TOKEN = os.getenv("BROKER_TOKEN", "").strip()
DEFAULT_STAKE = float(os.getenv("DEFAULT_STAKE", "10"))
WEEKEND_SYNTHETIC_FALLBACK = os.getenv("WEEKEND_SYNTHETIC_FALLBACK", "true").lower() == "true"

DERIV_WS_URL = f"wss://ws.derivws.com/websockets/v3?app_id={DERIV_APP_ID}"

PAIR_MAP: Dict[str, str] = {
    "EUR/USD": "frxEURUSD",
    "GBP/USD": "frxGBPUSD",
    "XAU/USD": "frxXAUUSD",
    "USD/JPY": "frxUSDJPY",
    "EUR/JPY": "frxEURJPY",
    "AUD/USD": "frxAUDUSD",
}

SYNTHETIC_MAP: Dict[str, str] = {
    "EUR/USD": "R_100",
    "GBP/USD": "R_75",
    "XAU/USD": "R_50",
    "USD/JPY": "R_25",
    "EUR/JPY": "R_10",
    "AUD/USD": "1HZ100V",
}

active_clients: Set[WebSocket] = set()
state = {
    "accountMode": "DEMO",
    "connected": False,
    "loginid": "—",
    "currency": "USD",
    "balance": 0.0,
    "profit": 0.0,
    "lastOrder": "بانتظار إشارة التنفيذ",
}


class ConnectRequest(BaseModel):
    accountMode: str = "DEMO"


class CommandRequest(BaseModel):
    type: str
    pair: str = ""
    direction: str = ""
    accountMode: str = "DEMO"
    riskPercent: float = 0.0
    strategies: List[str] = []
    copyMultiplier: str = "1x"


def get_token(mode: str) -> str:
    return BROKER_DEMO_TOKEN if mode == "DEMO" else BROKER_TOKEN


async def broadcast(payload: dict) -> None:
    data = json.dumps(payload)
    stale = []
    for ws in active_clients:
        try:
            await ws.send_text(data)
        except Exception:
            stale.append(ws)
    for ws in stale:
        active_clients.discard(ws)


async def deriv_authorize_and_balance(token: str) -> dict:
    if not token:
        return {"connected": False, "balance": 0.0, "currency": "USD", "loginid": "—"}

    async with websockets.connect(DERIV_WS_URL, ping_interval=20, ping_timeout=20) as ws:
        await ws.send(json.dumps({"authorize": token}))
        auth_resp = json.loads(await ws.recv())
        if "error" in auth_resp:
            raise RuntimeError(auth_resp["error"].get("message", "Authorization failed"))

        auth = auth_resp.get("authorize", {})
        return {
            "connected": True,
            "balance": float(auth.get("balance", 0.0)),
            "currency": auth.get("currency", "USD"),
            "loginid": auth.get("loginid", "—"),
        }


async def place_deriv_contract(ws, symbol: str, contract_type: str, stake: float, currency: str) -> dict:
    await ws.send(json.dumps({
        "proposal": 1,
        "amount": stake,
        "basis": "stake",
        "contract_type": contract_type,
        "currency": currency,
        "duration": 60,
        "duration_unit": "s",
        "symbol": symbol,
    }))
    prop_resp = json.loads(await ws.recv())
    if "error" in prop_resp:
        return {"error": prop_resp["error"]}

    proposal_id = prop_resp["proposal"]["id"]
    await ws.send(json.dumps({"buy": proposal_id, "price": stake}))
    buy_resp = json.loads(await ws.recv())
    if "error" in buy_resp:
        return {"error": buy_resp["error"]}

    return {"buy": buy_resp["buy"]}


async def execute_deriv_trade_task(cmd: CommandRequest) -> None:
    mode = "REAL" if cmd.accountMode == "REAL" else "DEMO"
    token = get_token(mode)
    if not token:
        await broadcast({
            "type": "TRADE_RESULT",
            "pair": cmd.pair or "EUR/USD",
            "direction": cmd.direction or "BUY",
            "status": "LOSS",
            "profit": 0.0,
            "accountMode": mode,
            "note": "Token missing on server",
        })
        return

    contract_type = "CALL" if cmd.direction.upper() == "BUY" else "PUT"
    symbol = PAIR_MAP.get(cmd.pair, "R_100")

    try:
        async with websockets.connect(DERIV_WS_URL, ping_interval=20, ping_timeout=20) as ws:
            await ws.send(json.dumps({"authorize": token}))
            auth_resp = json.loads(await ws.recv())
            if "error" in auth_resp:
                return

            auth = auth_resp.get("authorize", {})
            balance = float(auth.get("balance", 0.0))
            currency = auth.get("currency", "USD")

            # حساب مبلغ الصفقة من نسبة المخاطرة أو القيمة الافتراضية
            if cmd.riskPercent > 0 and balance > 0:
                stake = max(1.0, round(balance * (cmd.riskPercent / 100.0), 2))
            else:
                stake = max(1.0, DEFAULT_STAKE)

            res = await place_deriv_contract(ws, symbol, contract_type, stake, currency)

            # في عطلة نهاية الأسبوع أسواق الفوركس مغلقة، تحويل تلقائي للمؤشرات المستمرة 24/7 إن فُعل الخيار
            if "error" in res and WEEKEND_SYNTHETIC_FALLBACK:
                err_code = res["error"].get("code", "")
                if err_code in ("MarketIsClosed", "InvalidSymbol"):
                    fallback_symbol = SYNTHETIC_MAP.get(cmd.pair, "R_100")
                    res = await place_deriv_contract(ws, fallback_symbol, contract_type, stake, currency)
                    symbol = fallback_symbol

            if "error" in res:
                state["lastOrder"] = f"رفض التنفيذ: {res['error'].get('message', '')}"
                return

            contract_id = res["buy"]["contract_id"]
            state["lastOrder"] = f"صفقة نشطة #{contract_id} على {symbol}"

            # مراقبة العقد حتى انتهاء مدته (60 ثانية)
            await ws.send(json.dumps({
                "proposal_open_contract": 1,
                "contract_id": contract_id,
                "subscribe": 1,
            }))

            while True:
                msg = json.loads(await ws.recv())
                poc = msg.get("proposal_open_contract")
                if not poc:
                    continue
                if poc.get("is_sold") == 1:
                    trade_profit = float(poc.get("profit", 0.0))
                    is_win = trade_profit > 0
                    state["profit"] = round(state["profit"] + trade_profit, 2)
                    state["balance"] = round(balance + trade_profit, 2)
                    state["lastOrder"] = f"انتهت #{contract_id}: {'WIN' if is_win else 'LOSS'} ({trade_profit:+.2f})"

                    await broadcast({
                        "type": "TRADE_RESULT",
                        "pair": f"{cmd.pair} ({symbol})",
                        "direction": cmd.direction,
                        "status": "WIN" if is_win else "LOSS",
                        "profit": abs(trade_profit),
                        "accountMode": mode,
                        "note": f"Contract #{contract_id}",
                    })
                    await broadcast({
                        "type": "ACCOUNT_SYNC",
                        "accountMode": mode,
                        "balance": state["balance"],
                        "profit": state["profit"],
                    })
                    break
    except Exception as exc:
        state["lastOrder"] = f"خطأ اتصال: {exc}"


@app.get("/")
async def health_check():
    return {"status": "ok", "service": "Oscar MF AI Server", "accountMode": state["accountMode"]}


@app.post("/api/connect")
async def api_connect(req: ConnectRequest, request: Request):
    mode = "REAL" if req.accountMode == "REAL" else "DEMO"
    state["accountMode"] = mode
    token = get_token(mode)

    try:
        info = await deriv_authorize_and_balance(token)
        state["connected"] = info["connected"]
        state["balance"] = info["balance"]
        state["currency"] = info["currency"]
        state["loginid"] = info["loginid"]
    except Exception as exc:
        state["connected"] = False
        state["balance"] = 0.0
        state["lastOrder"] = str(exc)

    host = request.headers.get("host", "")
    scheme = request.headers.get("x-forwarded-proto", request.url.scheme)
    stream_url = f"{scheme}://{host}/platform" if host else ""

    return {
        "connected": state["connected"],
        "accountMode": state["accountMode"],
        "balance": state["balance"],
        "profit": state["profit"],
        "loginid": state["loginid"],
        "streamUrl": stream_url,
    }


@app.post("/api/command")
async def api_command(cmd: CommandRequest):
    if cmd.type == "SWITCH_ACCOUNT":
        mode = "REAL" if cmd.accountMode == "REAL" else "DEMO"
        state["accountMode"] = mode
        token = get_token(mode)
        try:
            info = await deriv_authorize_and_balance(token)
            state["connected"] = info["connected"]
            state["balance"] = info["balance"]
            state["loginid"] = info["loginid"]
        except Exception:
            state["connected"] = False
            state["balance"] = 0.0
        await broadcast({
            "type": "ACCOUNT_SYNC",
            "accountMode": mode,
            "balance": state["balance"],
            "profit": state["profit"],
        })

    elif cmd.type == "EXECUTE_ORDER":
        asyncio.create_task(execute_deriv_trade_task(cmd))

    return {"ok": True, "received": cmd.type}


@app.websocket("/ws")
async def websocket_endpoint(websocket: WebSocket):
    await websocket.accept()
    active_clients.add(websocket)
    try:
        while True:
            raw = await websocket.receive_text()
            msg = json.loads(raw)
            if msg.get("type") == "EXECUTE_ORDER":
                asyncio.create_task(execute_deriv_trade_task(CommandRequest(**msg)))
    except WebSocketDisconnect:
        active_clients.discard(websocket)


@app.get("/platform", response_class=HTMLResponse)
async def platform_view():
    return f"""
    <!DOCTYPE html>
    <html lang="ar" dir="rtl">
      <head><meta charset="UTF-8"><meta http-equiv="refresh" content="5"></head>
      <body style="margin:0;background:#030304;color:#FAF5E8;font-family:sans-serif;display:flex;align-items:center;justify-content:center;height:100vh;text-align:center;">
        <div style="border:1px solid #F5C443;border-radius:16px;padding:24px;background:#0A0A0D;max-width:360px;width:90%;">
          <h2 style="color:#FFE58F;margin-top:0;">بوابة التنفيذ الحية — السيرفر</h2>
          <p>الحساب: <strong style="color:#16E69A;">{state['accountMode']} ({state['loginid']})</strong></p>
          <p>الرصيد المسحوب: <strong style="color:#FFE58F;" dir="ltr">${state['balance']:.2f} {state['currency']}</strong></p>
          <p style="color:#B5A684;font-size:13px;">آخر حالة: {state['lastOrder']}</p>
        </div>
      </body>
    </html>
    """
