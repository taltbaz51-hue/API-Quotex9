#!/data/data/com.termux/files/usr/bin/bash
set -euo pipefail
cd "$(dirname "$0")"
pkg install -y python unzip
python -m venv .venv 2>/dev/null || true
.venv/bin/python -m pip install --upgrade pip
.venv/bin/python -m pip install -r requirements.txt -r requirements-dev.txt
.venv/bin/python -m py_compile main.py app.py user_store.py waker_engine.py quotex_client.py
.venv/bin/python -m pytest -q
if [ ! -f .env ]; then
  read -r -s -p "أدخل رمز المالك (16 حرفاً على الأقل؛ لن يظهر على الشاشة): " OWNER_PIN
  printf '\n'
  if [ "${#OWNER_PIN}" -lt 16 ]; then echo "رمز المالك قصير؛ يلزم 16 حرفاً على الأقل." >&2; exit 1; fi
  BRIDGE="$(.venv/bin/python -c 'import secrets; print(secrets.token_urlsafe(48))')"
  ADMIN="$(.venv/bin/python -c 'import secrets; print(secrets.token_urlsafe(48))')"
  umask 077
  printf 'SHIBL_DATA_DIR=./data\nSHIBL_ALLOW_REGISTRATION=true\nSHIBL_REQUIRE_ACTIVATION=true\nSHIBL_OWNER_PIN=%s\nSHIBL_BRIDGE_KEY=%s\nSHIBL_ADMIN_KEY=%s\n' "$OWNER_PIN" "$BRIDGE" "$ADMIN" > .env
  unset OWNER_PIN BRIDGE ADMIN
fi
chmod 600 .env
printf '\nنجح فحص الملفات والاختبارات. التشغيل الآن بوضع التحليل فقط.\n'
printf 'افتح http://127.0.0.1:8000 — للإيقاف اضغط CTRL+C.\n'
exec .venv/bin/uvicorn main:app --host 0.0.0.0 --port 8000
