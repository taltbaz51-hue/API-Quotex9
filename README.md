
# SHIBL

SHIBL is a demo-only Quotex connection server.

## Requirements
- Python 3.12
- A Quotex demo account
- HTTPS deployment

## Run locally
```bash
pip install -r requirements.txt
uvicorn main:app --host 0.0.0.0 --port 8000
```

## Render
Build command:
```bash
pip install -r requirements.txt
```

Start command:
```bash
uvicorn main:app --host 0.0.0.0 --port $PORT --workers 1
```

## API
Copy `.env.example` to `.env` and fill it in. Python 3.12+ is required.

- GET `/health`, GET `/api/status`
- POST `/api/connect` `{"account_type": "PRACTICE"}`
- GET `/api/account`, `/api/assets`, `/api/candles?asset=EURUSD_otc&period=60`
- POST `/api/demo/order` `{"asset":"EURUSD_otc","direction":"call","amount":1,"duration":60}`
- WS `/ws/market` (connection status)
- POST `/api/disconnect`

With `SHIBL_API_KEY` set, send `Authorization: Bearer <key>` (WebSocket: `?key=<key>`).
Orders are PRACTICE only. PyQuotex is unofficial and may break.
