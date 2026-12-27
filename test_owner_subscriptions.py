from fastapi.testclient import TestClient
import main
import user_store


def _db(monkeypatch, tmp_path):
    monkeypatch.setattr(user_store, 'DATA_DIR', tmp_path)
    monkeypatch.setattr(user_store, 'DB_PATH', tmp_path / 'owner-test.sqlite3')
    monkeypatch.setenv('SHIBL_OWNER_PIN', 'TEST-ONLY-OWNER-PIN-NOT-FOR-DEPLOYMENT')
    monkeypatch.setenv('SHIBL_REQUIRE_ACTIVATION', 'true')
    monkeypatch.setenv('SHIBL_ALLOW_REGISTRATION', 'true')


def test_owner_login_and_one_time_subscription_key(monkeypatch, tmp_path):
    _db(monkeypatch, tmp_path)
    with TestClient(main.app) as c:
        denied = c.post('/api/owner/activation-keys', json={'duration_days': 30})
        assert denied.status_code == 403
        login = c.post('/api/owner/login', json={'pin': 'TEST-ONLY-OWNER-PIN-NOT-FOR-DEPLOYMENT', 'device_key':'owner-device-key-000000000000000000000001'})
        assert login.status_code == 200
        headers = {'x-owner-session': login.json()['owner_session'], 'x-owner-device':'owner-device-key-000000000000000000000001'}
        made = c.post('/api/owner/activation-keys', headers=headers, json={'duration_days': 30})
        assert made.status_code == 200
        key = made.json()['activation_key']
        first = c.post('/api/auth/register', json={'username':'sub_one','password':'StrongPass123!','activation_key':key})
        assert first.status_code == 200
        second = c.post('/api/auth/register', json={'username':'sub_two','password':'StrongPass456!','activation_key':key})
        assert second.status_code == 400
        users = c.get('/api/owner/users', headers=headers)
        assert users.status_code == 200
        assert len(users.json()['users']) == 1
        assert 'password' not in users.text.lower()


def test_revoked_subscription_invalidates_existing_session(monkeypatch, tmp_path):
    _db(monkeypatch, tmp_path)
    with TestClient(main.app) as c:
        owner = c.post('/api/owner/login', json={'pin':'TEST-ONLY-OWNER-PIN-NOT-FOR-DEPLOYMENT', 'device_key':'owner-device-key-000000000000000000000002'}).json()['owner_session']
        h_owner = {'x-owner-session': owner, 'x-owner-device':'owner-device-key-000000000000000000000002'}
        key = c.post('/api/owner/activation-keys', headers=h_owner, json={'duration_days':7}).json()['activation_key']
        account = c.post('/api/auth/register', json={'username':'sub_three','password':'StrongPass789!','activation_key':key}).json()
        h_user = {'Authorization':'Bearer '+account['token']}
        assert c.get('/api/auth/me', headers=h_user).status_code == 200
        uid = account['user']['id']
        assert c.post(f'/api/owner/users/{uid}/revoke', headers=h_owner).status_code == 200
        assert c.get('/api/auth/me', headers=h_user).status_code == 401


def test_owner_device_is_bound_on_first_successful_login(monkeypatch, tmp_path):
    _db(monkeypatch, tmp_path)
    with TestClient(main.app) as c:
        first = 'owner-device-key-000000000000000000000003'
        other = 'other-device-key-000000000000000000000004'
        assert c.get('/api/owner/device-check', headers={'x-owner-device': first}).json()['claim_available'] is True
        login = c.post('/api/owner/login', json={'pin':'TEST-ONLY-OWNER-PIN-NOT-FOR-DEPLOYMENT','device_key':first})
        assert login.status_code == 200
        assert c.get('/api/owner/device-check', headers={'x-owner-device': first}).json()['is_owner_device'] is True
        assert c.get('/api/owner/device-check', headers={'x-owner-device': other}).json()['is_owner_device'] is False
        stolen_session = c.get('/api/owner/users', headers={'x-owner-session':login.json()['owner_session'],'x-owner-device':other})
        assert stolen_session.status_code == 403
        denied = c.post('/api/owner/login', json={'pin':'TEST-ONLY-OWNER-PIN-NOT-FOR-DEPLOYMENT','device_key':other})
        assert denied.status_code == 403


def test_hourly_activation_key_has_automatic_expiry(monkeypatch, tmp_path):
    _db(monkeypatch, tmp_path)
    with TestClient(main.app) as c:
        owner = c.post('/api/owner/login', json={'pin':'TEST-ONLY-OWNER-PIN-NOT-FOR-DEPLOYMENT','device_key':'owner-device-key-000000000000000000000005'}).json()['owner_session']
        headers = {'x-owner-session': owner, 'x-owner-device':'owner-device-key-000000000000000000000005'}
        before = __import__('time').time()
        made = c.post('/api/owner/activation-keys', headers=headers, json={'duration_hours':1})
        assert made.status_code == 200
        assert made.json()['duration_hours'] == 1
        assert 'price_amount' not in made.json()
        assert 'price_currency' not in made.json()
        key = made.json()['activation_key']
        registered = c.post('/api/auth/register', json={'username':'hour_user','password':'StrongPass987!','activation_key':key})
        assert registered.status_code == 200
        users = c.get('/api/owner/users', headers=headers).json()['users']
        expiry = users[0]['expires_at']
        assert before + 3590 <= expiry <= before + 3610
        assert users[0]['duration_hours'] == 1
        assert 'price_amount' not in users[0]
        assert 'price_currency' not in users[0]


def test_open_ended_activation_key_has_no_expiry(monkeypatch, tmp_path):
    _db(monkeypatch, tmp_path)
    with TestClient(main.app) as c:
        owner = c.post('/api/owner/login', json={'pin':'TEST-ONLY-OWNER-PIN-NOT-FOR-DEPLOYMENT','device_key':'owner-device-key-000000000000000000000006'}).json()['owner_session']
        headers = {'x-owner-session': owner, 'x-owner-device':'owner-device-key-000000000000000000000006'}
        made = c.post('/api/owner/activation-keys', headers=headers, json={'duration_hours':0})
        assert made.status_code == 200
        key = made.json()['activation_key']
        registered = c.post('/api/auth/register', json={'username':'open_user','password':'StrongPass654!','activation_key':key})
        assert registered.status_code == 200
        users = c.get('/api/owner/users', headers=headers).json()['users']
        assert users[0]['expires_at'] is None


def test_single_access_gate_owner_and_subscriber(monkeypatch, tmp_path):
    _db(monkeypatch, tmp_path)
    owner_device = 'owner-device-key-000000000000000000000021'
    subscriber_device = 'subscriber-device-key-0000000000000000000022'
    with TestClient(main.app) as c:
        owner = c.post('/api/access/activate', json={'key':'TEST-ONLY-OWNER-PIN-NOT-FOR-DEPLOYMENT','device_key':owner_device})
        assert owner.status_code == 200
        assert owner.json()['role'] == 'owner'
        owner_headers = {'x-owner-session':owner.json()['owner_session'],'x-owner-device':owner_device}
        made = c.post('/api/owner/activation-keys', headers=owner_headers, json={'duration_hours':720})
        assert made.status_code == 200
        key = made.json()['activation_key']
        subscriber = c.post('/api/access/activate', json={'key':key,'device_key':subscriber_device})
        assert subscriber.status_code == 200
        assert subscriber.json()['role'] == 'user'
        assert subscriber.json()['token'] == subscriber_device
        resumed = c.post('/api/access/resume', json={'device_key':subscriber_device})
        assert resumed.status_code == 200
        other_device = 'other-subscriber-device-000000000000000023'
        denied = c.post('/api/access/activate', json={'key':key,'device_key':other_device})
        assert denied.status_code == 400
        assert c.get('/api/owner/users', headers=owner_headers).status_code == 200


def test_owner_access_key_is_bound_to_first_device(monkeypatch, tmp_path):
    _db(monkeypatch, tmp_path)
    with TestClient(main.app) as c:
        first = 'owner-device-key-000000000000000000000031'
        other = 'other-owner-device-key-0000000000000000000032'
        ok = c.post('/api/access/activate', json={'key':'TEST-ONLY-OWNER-PIN-NOT-FOR-DEPLOYMENT','device_key':first})
        assert ok.status_code == 200 and ok.json()['role'] == 'owner'
        denied = c.post('/api/access/activate', json={'key':'TEST-ONLY-OWNER-PIN-NOT-FOR-DEPLOYMENT','device_key':other})
        assert denied.status_code == 403


def test_owner_pin_fails_closed_without_server_secret(monkeypatch, tmp_path):
    monkeypatch.setattr(user_store, 'DATA_DIR', tmp_path)
    monkeypatch.setattr(user_store, 'DB_PATH', tmp_path / 'no-owner-pin.sqlite3')
    monkeypatch.delenv('SHIBL_OWNER_PIN', raising=False)
    with TestClient(main.app) as c:
        response = c.post('/api/access/activate', json={
            'key': 'TEST-ONLY-OWNER-PIN-NOT-FOR-DEPLOYMENT',
            'device_key': 'owner-device-key-000000000000000000000099',
        })
        assert response.status_code == 503


def test_owner_pin_rotation_uses_authenticated_change_endpoint(monkeypatch, tmp_path):
    _db(monkeypatch, tmp_path)
    device = 'owner-device-key-000000000000000000000098'
    with TestClient(main.app) as c:
        login = c.post('/api/owner/login', json={
            'pin': 'TEST-ONLY-OWNER-PIN-NOT-FOR-DEPLOYMENT',
            'device_key': device,
        })
        assert login.status_code == 200
        headers = {
            'x-owner-session': login.json()['owner_session'],
            'x-owner-device': device,
        }
        changed = c.post('/api/owner/pin', headers=headers, json={
            'current_pin': 'TEST-ONLY-OWNER-PIN-NOT-FOR-DEPLOYMENT',
            'new_pin': 'TEST-ONLY-ROTATED-OWNER-PIN-2026',
        })
        assert changed.status_code == 200
        old = c.post('/api/owner/login', json={
            'pin': 'TEST-ONLY-OWNER-PIN-NOT-FOR-DEPLOYMENT',
            'device_key': device,
        })
        assert old.status_code == 401
        new = c.post('/api/owner/login', json={
            'pin': 'TEST-ONLY-ROTATED-OWNER-PIN-2026',
            'device_key': device,
        })
        assert new.status_code == 200
