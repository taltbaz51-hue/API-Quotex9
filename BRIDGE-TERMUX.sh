#!/data/data/com.termux/files/usr/bin/bash
set -euo pipefail
cd "$(dirname "$0")"
[ -f .env ] || { echo "شغّل DEPLOY-TERMUX.sh أولاً لإنشاء .env"; exit 1; }
.venv/bin/python -m pip install -r requirements-bridge.txt
if ! grep -q '^SHIBL_QUOTEX_MODE=' .env; then
  read -r -p "إيميل Quotex: " QEMAIL
  read -r -s -p "باسورد Quotex (لن يظهر): " QPASS; printf '\n'
  umask 077
  printf 'SHIBL_QUOTEX_MODE=pyquotex\nQUOTEX_EMAIL=%s\nQUOTEX_PASSWORD=%s\nQUOTEX_ACCOUNT=PRACTICE\nQUOTEX_AUTOCONNECT=true\nSHIBL_SCAN_LIMIT=6\n' "$QEMAIL" "$QPASS" >> .env
  unset QEMAIL QPASS
fi
chmod 600 .env
echo "الجسر مفعّل بوضع DEMO. REAL مقفول. شغّل: .venv/bin/uvicorn main:app --host 0.0.0.0 --port 8000"
