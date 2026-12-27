"""Regression tests for authentication on account and market routes."""
from fastapi.testclient import TestClient
import main
import user_store


def _db(monkeypatch, tmp_path):
    monkeypatch.setattr(user_store, 'DATA_DIR', tmp_path)
    monkeypatch.setattr(user_store, 'DB_PATH', tmp_path / 'route-auth.sqlite3')
    monkeypatch.setenv('SHIBL_OWNER_PIN', 'TEST-ONLY-OWNER-PIN-NOT-FOR-DEPLOYMENT')
    monkeypatch.setenv('SHIBL_ALLOW_REGISTRATION', 'true')


def test_owner_routes_reject_anonymous_and_owner_can_logout(monkeypatch, tmp_path):
    _db(monkeypatch, tmp_path)
    with TestClient(main.app) as c:
        assert c.get('/api/status').status_code == 403
        assert c.post('/api/connect', json={'account_type': 'DEMO'}).status_code == 403
        assert c.get('/api/account').status_code == 403
        assert c.post('/api/disconnect').status_code == 403
        device = 'owner-device-key-route-auth-00000001'
        login = c.post('/api/owner/login', json={'pin': 'TEST-ONLY-OWNER-PIN-NOT-FOR-DEPLOYMENT', 'device_key': device})
        assert login.status_code == 200
        headers = {'x-owner-session': login.json()['owner_session'], 'x-owner-device': device}
        assert c.get('/api/status', headers=headers).status_code == 200
        assert c.post('/api/owner/logout', headers=headers).status_code == 200
        assert c.get('/api/status', headers=headers).status_code == 403


def test_subscriber_market_routes_require_bearer_session(monkeypatch, tmp_path):
    _db(monkeypatch, tmp_path)
    with TestClient(main.app) as c:
        assert c.get('/api/assets').status_code == 401
        assert c.get('/api/candles').status_code == 401
        account = c.post('/api/auth/register', json={'username': 'route_user', 'password': 'StrongPass123!'})
        assert account.status_code == 200
        headers = {'Authorization': 'Bearer ' + account.json()['token']}
        # Authentication passes; unavailable broker data still fails closed.
        assert c.get('/api/assets', headers=headers).status_code == 503
        assert c.get('/api/candles', headers=headers).status_code == 503
