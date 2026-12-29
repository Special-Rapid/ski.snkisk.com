#!/bin/bash
set -euo pipefail
app=${1:?Missing app path}
platform=${2:?Missing platform}
case "$platform" in
    iphoneos|iphonesimulator) ;;
    *) echo 'Unexpected platform' >&2; exit 1 ;;
esac
test -s "$app/SkiMotion"
test "$(plutil -extract CFBundleIdentifier raw "$app/Info.plist")" = com.snkisk.ski
test "$(plutil -extract MinimumOSVersion raw "$app/Info.plist")" = 16.0
test "$(plutil -extract DTPlatformName raw "$app/Info.plist")" = "$platform"
test "$(plutil -extract DTSDKName raw "$app/Info.plist")" = "$platform$(xcrun --sdk "$platform" --show-sdk-version)"
test "$(plutil -extract CFBundleShortVersionString raw "$app/Info.plist")" = 0.1.0
test "$(plutil -extract CFBundleVersion raw "$app/Info.plist")" = 1
test -n "$(plutil -extract NSMotionUsageDescription raw "$app/Info.plist")"
python3 - "$app/Info.plist" <<'PY'
import plistlib
import sys

with open(sys.argv[1], "rb") as stream:
    info = plistlib.load(stream)
text = info.get("NSLocationWhenInUseUsageDescription", "")
if not all(word in text for word in ("速度", "進行方向", "緯度", "経度")):
    raise SystemExit("Missing explanation for optional speed and course")
if any(key.startswith("NSLocationAlways") for key in info) or "location" in info.get("UIBackgroundModes", []):
    raise SystemExit("Unexpected location permission")
PY
plutil -lint "$app/PrivacyInfo.xcprivacy"
zip_manifest="$app/ZIPFoundation_ZIPFoundation.bundle/PrivacyInfo.xcprivacy"
plutil -lint "$zip_manifest"
python3 - "$app/PrivacyInfo.xcprivacy" "$zip_manifest" <<'PY'
import plistlib
import sys
with open(sys.argv[1], "rb") as manifest:
    entries = plistlib.load(manifest)["NSPrivacyAccessedAPITypes"]
declared = {e["NSPrivacyAccessedAPIType"]: e["NSPrivacyAccessedAPITypeReasons"] for e in entries}
for category, reason in [("SystemBootTime", "35F9.1"), ("DiskSpace", "E174.1"), ("DiskSpace", "85F4.1")]:
    if reason not in declared["NSPrivacyAccessedAPICategory" + category]:
        raise SystemExit("Missing privacy reason for " + category)
with open(sys.argv[2], "rb") as stream:
    zip_entries = plistlib.load(stream).get("NSPrivacyAccessedAPITypes")
if not isinstance(zip_entries, list) or not zip_entries:
    raise SystemExit("Missing ZIPFoundation privacy declarations")
PY
test -s "$app/ThirdPartyNotices.txt"
test -s "$app/Assets.car"
test "$(plutil -extract CFBundleIcons.CFBundlePrimaryIcon.CFBundleIconName raw "$app/Info.plist")" = AppIcon

if [[ "$platform" == iphoneos ]]; then
    test ! -e "$app/_CodeSignature"
    python3 - "$app/SkiMotion" <<'PY'
from pathlib import Path
import re
import sys

binary = Path(sys.argv[1]).read_bytes()
if re.search(rb"-ski-[a-z0-9-]+-fixture", binary):
    raise SystemExit("Found a simulator fixture flag in the device executable")
PY
fi
