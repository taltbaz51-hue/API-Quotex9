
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
- GET `/` - server status
- GET `/health` - health check
- POST `/api/login` - connect a demo account
- GET `/api/account` - account balance
- POST `/api/command` - demo order only
- POST `/api/logout` - close session

## Login request
```json
{
  "email": "demo@example.com",
  "password": "YOUR_DEMO_PASSWORD"
}
```

The login response returns `sessionToken`.
Send it in later requests:
`Authorization: Bearer YOUR_SESSION_TOKEN`

## Demo-only safety
This server is intended for demo accounts only.
It does not provide a live trading endpoint.

## Important limitations
- PyQuotex is an unofficial third-party library, not an official Quotex API.
- Session data is stored in server memory and is lost on restart.
- Use one worker only with this in-memory session design.
- Use HTTPS. Never commit account credentials or session tokens.
- A successful order response does not mean the trade has won.
