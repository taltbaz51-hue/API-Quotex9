#!/data/data/com.termux/files/usr/bin/bash
set -e
pkg update -y
pkg upgrade -y
pkg install -y python unzip nano
python -m pip install --upgrade pip
python -m pip install -r requirements-termux.txt
if [ ! -f .env ]; then
  cp .env.example .env
  python - <<'PY'
import secrets
p='.env'
s=open(p,encoding='utf-8').read()
s=s.replace('change-this-to-a-long-random-owner-pin','SHIBL-'+secrets.token_urlsafe(28))
s=s.replace('change-this-bridge-key','bridge-'+secrets.token_urlsafe(32))
s=s.replace('change-this-admin-key','admin-'+secrets.token_urlsafe(32))
open(p,'w',encoding='utf-8').write(s)
PY
fi
mkdir -p data
printf '\nتم التثبيت. عدّل .env ثم شغّل: bash termux-start.sh\n'
