#!/data/data/com.termux/files/usr/bin/bash
set -euo pipefail
cd "$(dirname "$0")"
pkg install -y python python-numpy git
[ -f .env ] || bash termux-install.sh
[ -d .venv ] && ! grep -q 'include-system-site-packages = true' .venv/pyvenv.cfg && rm -rf .venv
[ -d .venv ] || python -m venv --system-site-packages .venv
.venv/bin/pip install -r requirements-termux.txt
.venv/bin/pip install -r requirements-bridge.txt
grep -q '^SHIBL_QUOTEX_MODE=' .env || printf '\nSHIBL_QUOTEX_MODE=pyquotex\n' >> .env
sed -i '/^SHIBL_ALLOW_REAL=/d' .env
printf '\nSHIBL_ALLOW_REAL=true\n' >> .env
chmod 600 .env
export SHIBL_DATA_DIR="$PWD/data"
exec .venv/bin/python -m uvicorn main:app --host 127.0.0.1 --port 8000
