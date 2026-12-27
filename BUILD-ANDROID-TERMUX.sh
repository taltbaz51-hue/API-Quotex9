#!/data/data/com.termux/files/usr/bin/bash
set -euo pipefail
cd "$(dirname "$0")"
if ! command -v gradle >/dev/null 2>&1; then echo "Gradle غير مثبت."; exit 2; fi
if [ -z "${ANDROID_HOME:-}" ] && [ -z "${ANDROID_SDK_ROOT:-}" ]; then echo "ANDROID_HOME أو ANDROID_SDK_ROOT غير مضبوط؛ يلزم Android SDK و Build Tools 35."; exit 2; fi
gradle --no-daemon --stacktrace :app:assembleDebug
APK="app/build/outputs/apk/debug/app-debug.apk"
test -s "$APK"
echo "APK جاهز: $APK"
