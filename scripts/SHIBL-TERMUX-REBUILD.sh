#!/data/data/com.termux/files/usr/bin/bash
# SHIBL phone rebuild: download the latest GitHub Actions APK and install as an update.
set -Eeuo pipefail

REPO="taltbaz51-hue/API-Quotex9"
BRANCH="shibl-v62-final"
APPDIR="$HOME/shibl-up65"
WORK="$HOME/shibl-github"
APK_DIR="$HOME/storage/downloads/SHIBL-APK-LATEST"

fail() { printf '\n[SHIBL] ERROR: %s\n' "$*" >&2; exit 1; }
say()  { printf '\n[SHIBL] %s\n' "$*"; }

command -v pkg >/dev/null 2>&1 || fail "شغّل السكربت داخل Termux."
termux-setup-storage >/dev/null 2>&1 || true

for bin in git gh python; do
  command -v "$bin" >/dev/null 2>&1 || pkg install -y "$bin"
done

mkdir -p "$HOME/storage/downloads"

if ! gh auth status >/dev/null 2>&1; then
  say "سجّل الدخول إلى GitHub."
  gh auth login -h github.com -p https -w
fi
gh auth setup-git

say "جلب نسخة GitHub الحالية..."
rm -rf "$WORK"
git clone --depth 1 -b "$BRANCH" "https://github.com/$REPO.git" "$WORK" ||
  fail "تعذر جلب المستودع أو الفرع."

JAVA_FILE="$WORK/app/src/main/java/com/shibl/trading/MainActivity.java"
HTML_FILE="$WORK/app/src/main/assets/index.html"
SERVER_FILE="$WORK/main.py"

[ -s "$JAVA_FILE" ] || fail "ملف MainActivity.java غير موجود."
[ -s "$HTML_FILE" ] || fail "ملف index.html غير موجود."
[ -s "$SERVER_FILE" ] || fail "ملف main.py غير موجود."

grep -q 'SHIBL b65' "$JAVA_FILE" ||
  fail "نسخة GitHub ليست نسخة SHIBL b65 المتوقعة. لم يتم تثبيت شيء."
grep -q '@app.post("/api/owner/auto-login")' "$SERVER_FILE" ||
  fail "مسار دخول المالك غير موجود في main.py."
grep -q 'async function ownerEntryDeviceCheck' "$HTML_FILE" ||
  fail "فحص جهاز المالك غير موجود في index.html."

# Upload this repaired helper to the repository from the user's authenticated Termux session.
mkdir -p "$WORK/scripts"
cp "$0" "$WORK/scripts/SHIBL-TERMUX-REBUILD.sh"
git -C "$WORK" config user.name "SHIBL"
git -C "$WORK" config user.email "shibl@users.noreply.github.com"
git -C "$WORK" add scripts/SHIBL-TERMUX-REBUILD.sh
if ! git -C "$WORK" diff --cached --quiet; then
  git -C "$WORK" commit -m "Add repaired SHIBL Termux rebuild helper"
  git -C "$WORK" push origin "$BRANCH" ||
    fail "تعذر رفع السكربت إلى GitHub. تحقق من صلاحية GitHub للحساب."
  SHA="$(git -C "$WORK" rev-parse HEAD)"
  say "تم رفع السكربت إلى GitHub. انتظار تشغيل البناء..."
  RUN_ID=""
  for i in $(seq 1 36); do
    RUN_ID="$(gh run list -R "$REPO" --commit "$SHA" --limit 1 --json databaseId -q '.[0].databaseId')"
    [ -n "$RUN_ID" ] && break
    sleep 5
  done
else
  say "السكربت موجود مسبقاً على GitHub؛ نستخدم آخر تشغيل بناء."
  RUN_JSON="$(gh run list -R "$REPO" --branch "$BRANCH" --limit 1 --json databaseId,status,conclusion,headSha)"
  RUN_ID="$(printf '%s' "$RUN_JSON" | python -c 'import json,sys; d=json.load(sys.stdin); print(d[0]["databaseId"] if d else "")')"
fi
[ -n "$RUN_ID" ] || fail "لم أجد تشغيل Actions. افتح تبويب Actions وشغّل بناء SHIBL APK."

say "متابعة بناء APK رقم $RUN_ID..."
gh run watch "$RUN_ID" -R "$REPO" --exit-status ||
  fail "فشل بناء APK. افتح سجل Actions لمعرفة الخطأ."

rm -rf "$APK_DIR"
mkdir -p "$APK_DIR"
gh run download "$RUN_ID" -R "$REPO" -n SHIBL-APK -D "$APK_DIR" ||
  fail "تعذر تنزيل artifact باسم SHIBL-APK."

APK="$(find "$APK_DIR" -type f -name '*.apk' -print -quit)"
[ -n "$APK" ] || fail "لم أجد ملف APK داخل artifact."

say "تم تنزيل APK: $APK"
say "سيتم فتح مثبت أندرويد. ثبّت كتحديث فوق التطبيق الحالي ولا تحذف التطبيق القديم أولاً."
if command -v termux-open >/dev/null 2>&1; then
  termux-open "$APK" || am start -a android.intent.action.VIEW -d "file://$APK" -t application/vnd.android.package-archive
else
  am start -a android.intent.action.VIEW -d "file://$APK" -t application/vnd.android.package-archive
fi

say "بعد تثبيت التحديث، ارجع إلى Termux لتشغيل السيرفر."
if [ -f "$APPDIR/termux-start.sh" ]; then
  exec bash "$APPDIR/termux-start.sh"
else
  say "لم أجد $APPDIR/termux-start.sh؛ شغّل أمر تشغيل السيرفر المعتاد يدوياً."
fi
