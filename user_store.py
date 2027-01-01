"""Per-user identity, session, preferences, memory and Waker learning storage."""
from __future__ import annotations
import hashlib, hmac, json, os, secrets, sqlite3, time
from pathlib import Path

DATA_DIR = Path(os.getenv("SHIBL_DATA_DIR", "./data"))
DB_PATH = DATA_DIR / "shibl_users.sqlite3"
SESSION_SECONDS = 60 * 60 * 24 * 30

def _db():
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(DB_PATH, timeout=15)
    db.row_factory = sqlite3.Row
    db.execute("PRAGMA journal_mode=WAL")
    db.execute("PRAGMA foreign_keys=ON")
    db.executescript("""
      CREATE TABLE IF NOT EXISTS users(
        id INTEGER PRIMARY KEY AUTOINCREMENT, username TEXT NOT NULL UNIQUE COLLATE NOCASE,
        password_hash TEXT NOT NULL, salt TEXT NOT NULL, role TEXT NOT NULL DEFAULT 'user',
        active INTEGER NOT NULL DEFAULT 1, created_at INTEGER NOT NULL);
      CREATE TABLE IF NOT EXISTS sessions(
        token_hash TEXT PRIMARY KEY, user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
        expires_at INTEGER NOT NULL, created_at INTEGER NOT NULL);
      CREATE TABLE IF NOT EXISTS device_sessions(
        device_hash TEXT PRIMARY KEY, user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
        created_at INTEGER NOT NULL, last_seen INTEGER NOT NULL);
      CREATE TABLE IF NOT EXISTS user_learning(
        id INTEGER PRIMARY KEY AUTOINCREMENT, user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
        pair TEXT NOT NULL, payload TEXT NOT NULL, created_at INTEGER NOT NULL);
      CREATE INDEX IF NOT EXISTS idx_user_learning ON user_learning(user_id,pair,id);
      CREATE TABLE IF NOT EXISTS user_memory(
        user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
        memory_key TEXT NOT NULL, value TEXT NOT NULL, updated_at INTEGER NOT NULL,
        PRIMARY KEY(user_id,memory_key));
      CREATE TABLE IF NOT EXISTS user_settings(
        user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
        setting_key TEXT NOT NULL, value TEXT NOT NULL, updated_at INTEGER NOT NULL,
        PRIMARY KEY(user_id,setting_key));
      CREATE TABLE IF NOT EXISTS waker_state(
        user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
        market TEXT NOT NULL, frame INTEGER NOT NULL, locked_pair TEXT,
        last_candle_ts REAL, missed_candles INTEGER NOT NULL DEFAULT 0,
        active_signal_id TEXT, updated_at INTEGER NOT NULL,
        PRIMARY KEY(user_id,market,frame));
      CREATE TABLE IF NOT EXISTS waker_signals(
        signal_id TEXT PRIMARY KEY, user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
        pair TEXT NOT NULL, market TEXT NOT NULL, frame INTEGER NOT NULL,
        signal_json TEXT NOT NULL, candle_ts REAL NOT NULL, outcome TEXT,
        created_at INTEGER NOT NULL, closed_at INTEGER);
      CREATE TABLE IF NOT EXISTS activation_keys(
        key_hash TEXT PRIMARY KEY, duration_days INTEGER, created_at INTEGER NOT NULL,
        expires_at INTEGER, claimed_by INTEGER REFERENCES users(id), claimed_at INTEGER,
        revoked INTEGER NOT NULL DEFAULT 0, duration_hours INTEGER,
        price_amount REAL NOT NULL DEFAULT 0, price_currency TEXT NOT NULL DEFAULT 'USD');
      CREATE TABLE IF NOT EXISTS owner_config(
        config_key TEXT PRIMARY KEY, config_value TEXT NOT NULL);
    """)
    # Backward-compatible migration for databases created before hour-based keys.
    cols = {row[1] for row in db.execute("PRAGMA table_info(activation_keys)")}
    if "duration_hours" not in cols:
        db.execute("ALTER TABLE activation_keys ADD COLUMN duration_hours INTEGER")
    if "price_amount" not in cols:
        db.execute("ALTER TABLE activation_keys ADD COLUMN price_amount REAL NOT NULL DEFAULT 0")
    if "price_currency" not in cols:
        db.execute("ALTER TABLE activation_keys ADD COLUMN price_currency TEXT NOT NULL DEFAULT 'USD'")
    return db

def _password(password: str, salt: bytes) -> str:
    return hashlib.pbkdf2_hmac("sha256", password.encode(), salt, 310000).hex()

def register(username: str, password: str):
    username = username.strip()
    if not (3 <= len(username) <= 32) or not all(c.isalnum() or c in "_.-" for c in username):
        raise ValueError("اسم المستخدم يجب أن يكون 3-32 حرفاً/رقماً أو ._- فقط")
    if len(password) < 10 or len(password) > 256:
        raise ValueError("كلمة المرور يجب أن تكون 10 أحرف على الأقل")
    salt = secrets.token_bytes(16)
    db = _db()
    try:
        cur = db.execute("INSERT INTO users(username,password_hash,salt,created_at) VALUES(?,?,?,?)",
                         (username, _password(password, salt), salt.hex(), int(time.time())))
        db.commit()
        return {"id": cur.lastrowid, "username": username, "role": "user"}
    except sqlite3.IntegrityError:
        raise ValueError("اسم المستخدم مستخدم بالفعل")
    finally: db.close()

def login(username: str, password: str):
    db = _db()
    try:
        row = db.execute("SELECT * FROM users WHERE username=? COLLATE NOCASE", (username.strip(),)).fetchone()
        if not row or not row["active"]: return None
        if not hmac.compare_digest(_password(password, bytes.fromhex(row["salt"])), row["password_hash"]): return None
        sub = db.execute("SELECT expires_at,revoked FROM activation_keys WHERE claimed_by=? ORDER BY claimed_at DESC LIMIT 1", (row["id"],)).fetchone()
        if sub and (sub["revoked"] or (sub["expires_at"] is not None and sub["expires_at"] <= int(time.time()))):
            return None
        token = secrets.token_urlsafe(40)
        now = int(time.time())
        db.execute("DELETE FROM sessions WHERE expires_at<=?", (now,))
        db.execute("INSERT INTO sessions(token_hash,user_id,expires_at,created_at) VALUES(?,?,?,?)",
                   (hashlib.sha256(token.encode()).hexdigest(), row["id"], now+SESSION_SECONDS, now))
        db.commit()
        return {"token": token, "expires_at": now+SESSION_SECONDS,
                "user": {"id": row["id"], "username": row["username"], "role": row["role"]}}
    finally: db.close()

def device_session(device_key: str):
    """Create/recover a passwordless per-browser device identity."""
    if not isinstance(device_key, str) or len(device_key) < 32 or len(device_key) > 256:
        raise ValueError("Invalid device key")
    device_hash = hashlib.sha256(device_key.encode()).hexdigest()
    now = int(time.time())
    db = _db()
    try:
        row = db.execute("SELECT user_id FROM device_sessions WHERE device_hash=?", (device_hash,)).fetchone()
        if row:
            db.execute("UPDATE device_sessions SET last_seen=? WHERE device_hash=?", (now, device_hash))
            db.commit()
            user_id = row["user_id"]
        else:
            salt = secrets.token_bytes(16)
            username = "device_" + device_hash[:20]
            cur = db.execute("INSERT INTO users(username,password_hash,salt,role,created_at) VALUES(?,?,?,?,?)",
                             (username, _password(secrets.token_urlsafe(48), salt), salt.hex(), "device", now))
            user_id = cur.lastrowid
            db.execute("INSERT INTO device_sessions(device_hash,user_id,created_at,last_seen) VALUES(?,?,?,?)",
                       (device_hash, user_id, now, now))
            db.commit()
        row = db.execute("SELECT id,username,role FROM users WHERE id=? AND active=1", (user_id,)).fetchone()
        if not row:
            raise ValueError("Device identity is disabled")
        return {"token": device_key, "user": dict(row), "device_session": True}
    finally:
        db.close()


def activate_with_key(device_key: str, activation_key: str):
    """Claim a one-time subscription key for this device and return a device token."""
    if not isinstance(device_key, str) or len(device_key) < 32 or len(device_key) > 256:
        raise ValueError("معرّف الجهاز غير صالح")
    if not isinstance(activation_key, str) or len(activation_key.strip()) < 12:
        raise ValueError("أدخل رمز الاشتراك")
    device_hash = hashlib.sha256(device_key.encode()).hexdigest()
    kh = _key_hash(activation_key)
    now = int(time.time())
    db = _db()
    try:
        db.execute("BEGIN IMMEDIATE")
        key = db.execute("SELECT * FROM activation_keys WHERE key_hash=?", (kh,)).fetchone()
        if not key or key["revoked"] or (key["expires_at"] is not None and key["expires_at"] <= now):
            raise ValueError("رمز الاشتراك غير صالح أو منتهي")
        bound = db.execute("SELECT user_id FROM device_sessions WHERE device_hash=?", (device_hash,)).fetchone()
        if key["claimed_by"] is not None:
            if not bound or int(bound["user_id"]) != int(key["claimed_by"]):
                raise ValueError("رمز الاشتراك مستخدم مسبقاً على جهاز آخر")
            user = db.execute("SELECT id,username,role,active FROM users WHERE id=?", (key["claimed_by"],)).fetchone()
            if not user or not user["active"]:
                raise ValueError("حساب الاشتراك موقوف")
            db.execute("UPDATE device_sessions SET last_seen=? WHERE device_hash=?", (now, device_hash))
            db.commit()
            return {"token": device_key, "user": {"id": user["id"], "username": user["username"], "role": user["role"]}, "expires_at": key["expires_at"], "resumed": True}
        if bound:
            raise ValueError("هذا الجهاز مرتبط بحساب آخر؛ لا يمكن ربط مفتاح جديد به")
        salt = secrets.token_bytes(16)
        username = "subscriber_" + device_hash[:20]
        cur = db.execute("INSERT INTO users(username,password_hash,salt,role,active,created_at) VALUES(?,?,?,?,1,?)",
                         (username, _password(secrets.token_urlsafe(48), salt), salt.hex(), "user", now))
        uid = cur.lastrowid
        changed = db.execute("UPDATE activation_keys SET claimed_by=?,claimed_at=? WHERE key_hash=? AND claimed_by IS NULL AND revoked=0",
                             (uid, now, kh))
        if changed.rowcount != 1:
            raise ValueError("تعذر حجز رمز الاشتراك؛ حاول مرة أخرى")
        db.execute("INSERT INTO device_sessions(device_hash,user_id,created_at,last_seen) VALUES(?,?,?,?)",
                   (device_hash, uid, now, now))
        db.commit()
        return {"token": device_key, "user": {"id": uid, "username": username, "role": "user"}, "expires_at": key["expires_at"], "resumed": False}
    except Exception:
        db.rollback()
        raise
    finally:
        db.close()

def resolve_token(token: str):
    if not token: return None
    db = _db()
    try:
        now = int(time.time())
        token_hash = hashlib.sha256(token.encode()).hexdigest()
        row = db.execute("SELECT u.id,u.username,u.role FROM sessions s JOIN users u ON u.id=s.user_id WHERE s.token_hash=? AND s.expires_at>? AND u.active=1 AND NOT EXISTS (SELECT 1 FROM activation_keys k WHERE k.claimed_by=u.id AND (k.revoked=1 OR (k.expires_at IS NOT NULL AND k.expires_at<=?)))",
                         (token_hash, now, now)).fetchone()
        if row:
            return dict(row)
        row = db.execute("SELECT u.id,u.username,u.role FROM device_sessions d JOIN users u ON u.id=d.user_id WHERE d.device_hash=? AND u.active=1 AND NOT EXISTS (SELECT 1 FROM activation_keys k WHERE k.claimed_by=u.id AND (k.revoked=1 OR (k.expires_at IS NOT NULL AND k.expires_at<=?)))",
                         (token_hash, now)).fetchone()
        if row:
            db.execute("UPDATE device_sessions SET last_seen=? WHERE device_hash=?", (now, token_hash)); db.commit()
        return dict(row) if row else None
    finally: db.close()

def logout(token: str):
    if not token: return
    db = _db()
    try:
        db.execute("DELETE FROM sessions WHERE token_hash=?", (hashlib.sha256(token.encode()).hexdigest(),)); db.commit()
    finally: db.close()

def list_users():
    db = _db()
    try: return [dict(x) for x in db.execute("SELECT id,username,role,active,created_at FROM users ORDER BY id").fetchall()]
    finally: db.close()

def set_user_active(user_id: int, active: bool):
    db = _db()
    try:
        cur = db.execute("UPDATE users SET active=? WHERE id=?", (1 if active else 0, user_id))
        if cur.rowcount and not active:
            db.execute("DELETE FROM sessions WHERE user_id=?", (user_id,))
        db.commit()
        return cur.rowcount > 0
    finally: db.close()

def _key_hash(value: str) -> str:
    return hashlib.sha256(value.strip().upper().encode()).hexdigest()

def create_activation_key(duration_hours):
    # 0 means unlimited/open-ended; all other values expire automatically.
    if duration_hours not in (1, 3, 6, 12, 24, 168, 720, 2160, 8760, 0):
        raise ValueError("مدة الاشتراك غير صالحة")
    raw = "SHIBL-" + secrets.token_hex(5).upper() + "-" + secrets.token_hex(3).upper()
    now = int(time.time())
    expires = None if duration_hours == 0 else now + duration_hours * 3600
    days = 0 if duration_hours == 0 else max(1, (duration_hours + 23) // 24)
    db = _db()
    try:
        db.execute("INSERT INTO activation_keys(key_hash,duration_days,duration_hours,created_at,expires_at) VALUES(?,?,?,?,?)",
                   (_key_hash(raw), days, duration_hours, now, expires))
        db.commit()
    finally: db.close()
    return raw

def register_with_activation(username, password, activation_key):
    if not isinstance(activation_key, str) or len(activation_key.strip()) < 12:
        raise ValueError("مفتاح الاشتراك مطلوب")
    username = username.strip()
    if not (3 <= len(username) <= 32) or not all(c.isalnum() or c in "_.-" for c in username):
        raise ValueError("اسم المستخدم يجب أن يكون 3-32 حرفاً/رقماً أو ._- فقط")
    if len(password) < 10 or len(password) > 256:
        raise ValueError("كلمة المرور يجب أن تكون 10 أحرف على الأقل")
    salt = secrets.token_bytes(16); now = int(time.time()); kh = _key_hash(activation_key)
    db = _db()
    try:
        db.execute("BEGIN IMMEDIATE")
        key = db.execute("SELECT * FROM activation_keys WHERE key_hash=?", (kh,)).fetchone()
        if not key or key["claimed_by"] is not None or key["revoked"]:
            raise ValueError("مفتاح الاشتراك غير صالح أو مستخدم مسبقاً")
        cur = db.execute("INSERT INTO users(username,password_hash,salt,role,active,created_at) VALUES(?,?,?,?,1,?)",
                         (username, _password(password, salt), salt.hex(), "user", now))
        uid = cur.lastrowid
        # New keys carry an exact expiry timestamp from creation; legacy keys
        # without duration_hours retain their historical day-based behavior.
        if key["duration_hours"] is not None:
            expires = key["expires_at"]
        else:
            expires = None if key["duration_days"] == 0 else now + int(key["duration_days"]) * 86400
        db.execute("UPDATE activation_keys SET claimed_by=?,claimed_at=?,expires_at=? WHERE key_hash=? AND claimed_by IS NULL",
                   (uid, now, expires, kh))
        if db.total_changes < 2:
            raise ValueError("تعذر ربط مفتاح الاشتراك بالحساب")
        db.commit()
        return {"id": uid, "username": username, "role": "user", "subscription_expires_at": expires}
    except sqlite3.IntegrityError:
        db.rollback(); raise ValueError("اسم المستخدم مستخدم بالفعل")
    except Exception:
        db.rollback(); raise
    finally: db.close()

def subscription_users():
    db = _db()
    try:
        rows = db.execute("SELECT u.id,u.username,u.active,u.created_at,k.duration_days,k.duration_hours,k.expires_at,k.revoked,k.claimed_at FROM users u LEFT JOIN activation_keys k ON k.claimed_by=u.id WHERE u.role='user' ORDER BY u.id DESC").fetchall()
        return [dict(r) for r in rows]
    finally: db.close()

def revoke_subscription(user_id: int, revoked: bool):
    db = _db()
    try:
        cur = db.execute("UPDATE activation_keys SET revoked=? WHERE claimed_by=?", (1 if revoked else 0, user_id))
        if revoked: db.execute("DELETE FROM sessions WHERE user_id=?", (user_id,))
        db.commit(); return cur.rowcount > 0
    finally: db.close()

def renew_subscription(user_id: int, duration_days: int):
    if duration_days not in (7, 30, 90, 365, 0):
        raise ValueError("مدة التجديد غير صالحة")
    now = int(time.time())
    db = _db()
    try:
        row = db.execute("SELECT key_hash,expires_at FROM activation_keys WHERE claimed_by=? ORDER BY claimed_at DESC LIMIT 1", (user_id,)).fetchone()
        if not row: return False
        base = max(now, int(row["expires_at"] or now))
        expiry = None if duration_days == 0 else base + duration_days * 86400
        db.execute("UPDATE activation_keys SET expires_at=?,duration_days=?,revoked=0 WHERE key_hash=?", (expiry,duration_days,row["key_hash"]))
        db.execute("UPDATE users SET active=1 WHERE id=?", (user_id,))
        db.commit(); return True
    finally: db.close()

def set_owner_config(key: str, value: str):
    db = _db()
    try:
        db.execute("INSERT INTO owner_config(config_key,config_value) VALUES(?,?) ON CONFLICT(config_key) DO UPDATE SET config_value=excluded.config_value", (key,value)); db.commit()
    finally: db.close()

def get_owner_config(key: str):
    db = _db()
    try:
        row = db.execute("SELECT config_value FROM owner_config WHERE config_key=?", (key,)).fetchone()
        return row[0] if row else None
    finally: db.close()

def learning_history(user_id: int, pair: str):
    db = _db()
    try:
        rows = db.execute("SELECT payload FROM user_learning WHERE user_id=? AND pair=? ORDER BY id DESC LIMIT 100", (user_id,pair)).fetchall()
        return [json.loads(r[0]) for r in reversed(rows)]
    finally: db.close()

def learning_records(user_id: int, limit: int = 100):
    limit = max(1, min(int(limit), 100))
    db = _db()
    try:
        rows = db.execute("SELECT pair,payload,created_at FROM user_learning WHERE user_id=? ORDER BY id DESC LIMIT ?",
                          (user_id, limit)).fetchall()
        return [{"pair": r["pair"], **json.loads(r["payload"]), "created_at": r["created_at"]} for r in rows]
    finally:
        db.close()


def add_learning(user_id: int, pair: str, payload: dict):
    db = _db()
    try:
        db.execute("INSERT INTO user_learning(user_id,pair,payload,created_at) VALUES(?,?,?,?)",
                   (user_id,pair,json.dumps(payload,separators=(",",":")),int(time.time())))
        db.commit()
        return db.execute("SELECT COUNT(*) FROM user_learning WHERE user_id=? AND pair=?",(user_id,pair)).fetchone()[0]
    finally: db.close()

def memory_get(user_id: int):
    db = _db()
    try: return {r["memory_key"]: json.loads(r["value"]) for r in db.execute("SELECT memory_key,value FROM user_memory WHERE user_id=?",(user_id,)).fetchall()}
    finally: db.close()

def memory_set(user_id: int, key: str, value):
    if not (1 <= len(key) <= 64): raise ValueError("Invalid memory key")
    encoded = json.dumps(value, ensure_ascii=False, separators=(",",":"))
    if len(encoded) > 16000: raise ValueError("Memory value is too large")
    db = _db()
    try:
        db.execute("INSERT INTO user_memory(user_id,memory_key,value,updated_at) VALUES(?,?,?,?) ON CONFLICT(user_id,memory_key) DO UPDATE SET value=excluded.value,updated_at=excluded.updated_at",
                   (user_id,key,encoded,int(time.time())))
        db.commit()
    finally: db.close()

def memory_delete(user_id: int, key: str):
    db = _db()
    try: db.execute("DELETE FROM user_memory WHERE user_id=? AND memory_key=?",(user_id,key)); db.commit()
    finally: db.close()

def setting_get(user_id: int, key: str, default=None):
    db = _db()
    try:
        row=db.execute("SELECT value FROM user_settings WHERE user_id=? AND setting_key=?",(user_id,key)).fetchone()
        return json.loads(row[0]) if row else default
    finally: db.close()

def setting_set(user_id: int, key: str, value):
    if not isinstance(key, str) or not (1 <= len(key) <= 64):
        raise ValueError("Invalid setting key")
    encoded=json.dumps(value,ensure_ascii=False,separators=(",",":"))
    if len(encoded)>16000: raise ValueError("Setting too large")
    db=_db()
    try:
        db.execute("INSERT INTO user_settings(user_id,setting_key,value,updated_at) VALUES(?,?,?,?) ON CONFLICT(user_id,setting_key) DO UPDATE SET value=excluded.value,updated_at=excluded.updated_at",
                   (user_id,key,encoded,int(time.time()))); db.commit()
    finally: db.close()

def scan_state(user_id: int, market: str, frame: int):
    db=_db()
    try:
        row=db.execute("SELECT * FROM waker_state WHERE user_id=? AND market=? AND frame=?",(user_id,market,frame)).fetchone()
        return dict(row) if row else None
    finally: db.close()

def save_scan_state(user_id: int, market: str, frame: int, locked_pair=None, last_candle_ts=None, missed_candles=0, active_signal_id=None):
    db=_db()
    try:
        db.execute("INSERT INTO waker_state(user_id,market,frame,locked_pair,last_candle_ts,missed_candles,active_signal_id,updated_at) VALUES(?,?,?,?,?,?,?,?) ON CONFLICT(user_id,market,frame) DO UPDATE SET locked_pair=excluded.locked_pair,last_candle_ts=excluded.last_candle_ts,missed_candles=excluded.missed_candles,active_signal_id=excluded.active_signal_id,updated_at=excluded.updated_at",
                   (user_id,market,frame,locked_pair,last_candle_ts,missed_candles,active_signal_id,int(time.time()))); db.commit()
    finally: db.close()

def save_signal(user_id: int, pair: str, market: str, frame: int, signal: dict, candle_ts: float):
    signal_id=secrets.token_urlsafe(18)
    db=_db()
    try:
        db.execute("INSERT INTO waker_signals(signal_id,user_id,pair,market,frame,signal_json,candle_ts,created_at) VALUES(?,?,?,?,?,?,?,?)",
                   (signal_id,user_id,pair,market,frame,json.dumps(signal,ensure_ascii=False,separators=(",",":")),candle_ts,int(time.time())))
        db.commit(); return signal_id
    finally: db.close()

def close_signal(user_id: int, signal_id: str, outcome: str):
    outcome = str(outcome).strip().lower()
    if outcome not in ("win", "loss"):
        raise ValueError("outcome must be win or loss")
    db = _db()
    try:
        db.execute("BEGIN IMMEDIATE")
        row = db.execute("SELECT * FROM waker_signals WHERE signal_id=? AND user_id=?",
                         (signal_id, user_id)).fetchone()
        if not row:
            db.rollback()
            return None
        if row["outcome"]:
            db.rollback()
            raise ValueError("تم تسجيل نتيجة هذه الإشارة مسبقاً")
        signal = json.loads(row["signal_json"])
        payload = {
            "outcome": outcome,
            "checks": {c["key"]: {"passed": bool(c["passed"])} for c in signal.get("checks", [])},
            "timestamp": int(time.time() * 1000),
            "pair": row["pair"], "frame": row["frame"], "source": "user_confirmed",
        }
        changed = db.execute("UPDATE waker_signals SET outcome=?,closed_at=? WHERE signal_id=? AND user_id=? AND outcome IS NULL",
                             (outcome, int(time.time()), signal_id, user_id)).rowcount
        if changed != 1:
            db.rollback()
            raise ValueError("تم تسجيل نتيجة هذه الإشارة مسبقاً")
        db.execute("INSERT INTO user_learning(user_id,pair,payload,created_at) VALUES(?,?,?,?)",
                   (user_id, row["pair"], json.dumps(payload, separators=(",", ":")), int(time.time())))
        db.execute("UPDATE waker_state SET locked_pair=NULL,active_signal_id=NULL,missed_candles=0,last_candle_ts=NULL,updated_at=? WHERE user_id=? AND market=? AND frame=? AND active_signal_id=?",
                   (int(time.time()), user_id, row["market"], row["frame"], signal_id))
        count = db.execute("SELECT COUNT(*) FROM user_learning WHERE user_id=? AND pair=?",
                           (user_id, row["pair"])).fetchone()[0]
        db.commit()
        return {"pair": row["pair"], "learning_samples": count,
                "adaptive_enabled": count >= 20, "source": "user_confirmed"}
    except Exception:
        if db.in_transaction:
            db.rollback()
        raise
    finally:
        db.close()

def get_signal(user_id: int, signal_id: str):
    db=_db()
    try:
        row=db.execute("SELECT signal_id,pair,market,frame,signal_json,candle_ts,outcome FROM waker_signals WHERE signal_id=? AND user_id=?",(signal_id,user_id)).fetchone()
        if not row: return None
        result=dict(row); result["signal"]=json.loads(result.pop("signal_json")); return result
    finally: db.close()
