#!/data/data/com.termux/files/usr/bin/bash
set -e
cd "$(dirname "$0")"
if [ ! -f .env ]; then echo 'ملف .env غير موجود؛ شغّل bash termux-install.sh أولاً'; exit 1; fi
export SHIBL_DATA_DIR="$PWD/data"
exec python -m uvicorn main:app --host 127.0.0.1 --port 8000
