"""HTTP smoke tests for the SHIBL web app's safe defaults and user isolation."""
from fastapi.testclient import TestClient
import main
import user_store


def test_web_health_and_ui_are_served():
    with TestClient(main.app) as client:
        health = client.get('/health')
        assert health.status_code == 200
        assert health.json()['version'] == '0.3.6'
        page = client.get('/')
        assert page.status_code == 200
        assert '𓃦 شـبـل الـتـداول 𓃦' in page.text
        assert 'سعر الاشتراك' not in page.text
        assert 'ownerKeyPrice' not in page.text
        assert 'المتبقي:' in page.text


def test_auth_memory_and_trade_fail_closed(monkeypatch, tmp_path):
    monkeypatch.setattr(user_store, 'DATA_DIR', tmp_path)
    monkeypatch.setattr(user_store, 'DB_PATH', tmp_path / 'api-test.sqlite3')
    monkeypatch.setenv('SHIBL_ALLOW_REGISTRATION', 'true')
    with TestClient(main.app) as client:
        first = client.post('/api/auth/register', json={'username':'web_alpha','password':'StrongPass123!'})
        second = client.post('/api/auth/register', json={'username':'web_beta','password':'StrongPass456!'})
        assert first.status_code == second.status_code == 200
        token1 = first.json()['token']
        token2 = second.json()['token']
        h1 = {'Authorization': f'Bearer {token1}'}
        h2 = {'Authorization': f'Bearer {token2}'}
        saved = client.put('/api/user/memory', headers=h1, json={'key':'favorite_market','value':'OTC'})
        assert saved.status_code == 200
        assert client.get('/api/user/memory', headers=h2).json()['memory'] == {}
        assert client.post('/api/trade', json={'pair':'EURUSD','direction':'CALL'}).status_code == 423
        assert client.post('/api/demo/order', headers=h1, json={'pair':'EURUSD','direction':'CALL'}).status_code == 503
        caps = client.get('/api/capabilities').json()
        assert caps['users_and_isolation'] is True
        assert caps['quotex_account_bridge'] is False
        assert caps['real_broker_execution'] is False


def test_server_bootstrap_never_claims_quotex_account_is_connected():
    with TestClient(main.app) as client:
        data = client.get('/api/bootstrap?mode=DEMO').json()
        assert data['server_online'] is True
        assert data['account_connected'] is False
        assert data['synced'] is False
        assert data['execution_enabled'] is False


def test_demo_order_requires_a_user_and_never_fabricates_a_fill(monkeypatch, tmp_path):
    monkeypatch.setattr(user_store, 'DATA_DIR', tmp_path)
    monkeypatch.setattr(user_store, 'DB_PATH', tmp_path / 'demo-order.sqlite3')
    monkeypatch.setenv('SHIBL_ALLOW_REGISTRATION', 'true')
    with TestClient(main.app) as client:
        denied = client.post('/api/demo/order', json={'pair': 'EURUSD', 'direction': 'CALL'})
        assert denied.status_code == 401
        account = client.post('/api/auth/register', json={'username': 'paper_user', 'password': 'StrongPass789!'})
        headers = {'Authorization': 'Bearer ' + account.json()['token']}
        rejected = client.post('/api/demo/order', headers=headers, json={'pair': 'EURUSD', 'direction': 'CALL'})
        assert rejected.status_code == 503
        assert 'لم يتم إرسال الصفقة' in rejected.json()['detail']


def test_bridge_key_does_not_make_market_data_trusted(monkeypatch):
    import time
    from datetime import datetime, timezone
    monkeypatch.setenv('SHIBL_BRIDGE_KEY', 'test-bridge-secret')
    now = int(time.time())
    candles = []
    for i in range(35):
        stamp = datetime.fromtimestamp(now - (35 - i) * 60, timezone.utc).isoformat()
        candles.append({'timestamp': stamp, 'open': 1.0, 'high': 1.1, 'low': 0.9, 'close': 1.02, 'isOpen': False})
    with TestClient(main.app) as client:
        accepted = client.post('/api/bridge/candles', headers={'x-bridge-key':'test-bridge-secret'}, json={
            'pair':'EURUSD', 'market':'STANDARD', 'frame':60, 'candles':candles
        })
        assert accepted.status_code == 200
        assert accepted.json()['market_data_ready'] is False
        status = client.get('/api/bridge/status').json()
        assert status['market_data_received'] is True
        assert status['market_data_ready'] is False
        assert status['account_connected'] is False


def test_shibl_lion_image_is_served():
    from fastapi.testclient import TestClient
    import main
    with TestClient(main.app) as client:
        response = client.get('/shibl-lion-emblem.png')
        assert response.status_code == 200
        assert response.headers['content-type'].startswith('image/png')
        assert response.content[:8] == b'\x89PNG\r\n\x1a\n'


def test_waker_best_live_is_subscriber_authenticated_and_read_only(monkeypatch, tmp_path):
    monkeypatch.setattr(user_store, 'DATA_DIR', tmp_path)
    monkeypatch.setattr(user_store, 'DB_PATH', tmp_path / 'waker-auth.sqlite3')
    monkeypatch.setenv('SHIBL_ALLOW_REGISTRATION', 'true')
    main._bridge_market_cache.clear()
    with TestClient(main.app) as client:
        denied = client.get('/api/waker/best-live?market=STANDARD&frame=60')
        assert denied.status_code == 401
        account = client.post('/api/auth/register', json={
            'username': 'waker_user', 'password': 'StrongPassWaker123!'
        })
        assert account.status_code == 200
        headers = {'Authorization': 'Bearer ' + account.json()['token']}
        result = client.get('/api/waker/best-live?market=STANDARD&frame=60', headers=headers)
        assert result.status_code == 200
        payload = result.json()
        assert payload['ok'] is True
        assert payload['signal'] is None
        assert payload['read_only'] is True
        assert payload['execution_enabled'] is False
        assert payload['verification_required'] is False


def test_web_ui_wires_subscriber_session_and_read_only_waker():
    with TestClient(main.app) as client:
        page = client.get('/').text
        assert "Authorization': 'Bearer ' + token" in page
        assert "'/api/waker/best-live?market='" in page
        assert 'تحليل Waker نشط — قراءة فقط' in page
        assert 'لا يوجد موصل Quotex موثّق' in page
