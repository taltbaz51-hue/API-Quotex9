#!/data/data/com.termux/files/usr/bin/bash
set -euo pipefail
cd "$(dirname "$0")"

if ! git rev-parse --is-inside-work-tree >/dev/null 2>&1; then
  git init
fi
git branch -M main

if ! git remote get-url origin >/dev/null 2>&1; then
  echo "أدخل رابط مستودع GitHub المخصص لمشروع شبل التداول:"
  read -r REPO_URL
  if [ -z "$REPO_URL" ]; then echo "لم يتم إدخال رابط المستودع."; exit 1; fi
  git remote add origin "$REPO_URL"
fi

REMOTE_URL="$(git remote get-url origin)"
echo "المستودع الذي سيستقبل الرفع: $REMOTE_URL"
read -r -p "للتأكيد اكتب PUSH بالحروف الكبيرة: " CONFIRM
if [ "$CONFIRM" != "PUSH" ]; then
  echo "تم إلغاء الرفع دون إرسال أي ملفات."
  exit 1
fi

if [ -z "$(git config user.name || true)" ]; then
  read -r -p "Git name: " GIT_NAME
  git config user.name "$GIT_NAME"
fi
if [ -z "$(git config user.email || true)" ]; then
  read -r -p "Git email: " GIT_EMAIL
  git config user.email "$GIT_EMAIL"
fi

PYTHON_BIN="python"
if [ -x .venv/bin/python ]; then PYTHON_BIN=".venv/bin/python"; fi
"$PYTHON_BIN" -m py_compile main.py user_store.py waker_engine.py quotex_client.py app.py
"$PYTHON_BIN" -m pytest -q
git add .
if ! git diff --cached --quiet; then
  git commit -m "Shibl Trading web inspection build"
fi
git push -u origin main

echo
echo "تم رفع الكود إلى GitHub."
echo "إذا كانت خدمة Render مرتبطة بهذا المستودع فسيبدأ النشر التلقائي."
echo "تحقق من Render ومن /health قبل اعتبار النشر مكتملاً."
