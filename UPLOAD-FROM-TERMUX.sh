#!/data/data/com.termux/files/usr/bin/bash
set -euo pipefail
REPO="https://github.com/taltbaz51-hue/API-Quotex9.git"
BRANCH="shibl-v62-final"
if ! command -v git >/dev/null 2>&1; then pkg install -y git; fi
if ! command -v gh >/dev/null 2>&1; then pkg install -y gh; fi
if ! gh auth status >/dev/null 2>&1; then
  echo "سجّل الدخول إلى GitHub الآن عبر المتصفح. لا ترسل رمز الدخول لأي شخص."
  gh auth login -h github.com -p https -w
fi
if [ ! -d .git ]; then git init; fi
git checkout -B "$BRANCH"
git add -A
git reset -- .env .env.* session.json '*.sqlite' '*.sqlite3' '*.db' 2>/dev/null || true
if git diff --cached --quiet; then echo "لا توجد ملفات جديدة للرفع."; exit 0; fi
git -c user.name="SHIBL Mobile Build" -c user.email="shibl-mobile@users.noreply.github.com" commit -m "Prepare SHIBL V62 final mobile package"
git remote remove origin 2>/dev/null || true
git remote add origin "$REPO"
git push -u origin "$BRANCH"
echo "تم رفع الملفات إلى الفرع: $BRANCH"
echo "افتح Actions في المستودع وشغّل Build SHIBL Android APK."
