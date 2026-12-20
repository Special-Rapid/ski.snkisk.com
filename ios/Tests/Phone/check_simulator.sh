#!/bin/bash
set -euo pipefail
cd "$(dirname "$0")/../../.."
: "$RUNNER_TEMP"
build="$RUNNER_TEMP/PhoneBuild"
simulator=$(xcrun simctl list devices available -j | python3 -c '
import json, sys
major = int(sys.argv[1].split(".")[0])
devices = []
for runtime, items in json.load(sys.stdin)["devices"].items():
    if ".iOS-" not in runtime:
        continue
    version = tuple(map(int, runtime.split(".iOS-")[-1].split("-")))
    if 16 <= version[0] <= major:
        devices.extend((version, d["name"], d["udid"]) for d in items
                       if d["name"].startswith("iPhone") and d["isAvailable"])
print(max(devices)[2])' "$(xcrun --sdk iphonesimulator --show-sdk-version)")
xcodebuild -project ios/Phone/SkiMotion.xcodeproj -scheme SkiMotion \
    -destination "platform=iOS Simulator,id=$simulator" -derivedDataPath "$build" \
    -parallel-testing-enabled NO test
app="$build/Build/Products/Debug-iphonesimulator/SkiMotion.app"
test "$(plutil -extract CFBundleShortVersionString raw "$app/Info.plist")" = 0.1.0
test "$(plutil -extract CFBundleVersion raw "$app/Info.plist")" = 1
test -n "$(plutil -extract NSMotionUsageDescription raw "$app/Info.plist")"
plutil -lint "$app/PrivacyInfo.xcprivacy"
python3 - "$app/PrivacyInfo.xcprivacy" <<'PY'
import plistlib
import sys
with open(sys.argv[1], "rb") as manifest:
    entries = plistlib.load(manifest)["NSPrivacyAccessedAPITypes"]
declared = {e["NSPrivacyAccessedAPIType"]: e["NSPrivacyAccessedAPITypeReasons"] for e in entries}
for category, reason in [("SystemBootTime", "35F9.1"), ("DiskSpace", "E174.1")]:
    if reason not in declared["NSPrivacyAccessedAPICategory" + category]:
        raise SystemExit("Missing privacy reason for " + category)
PY
test -s "$app/ThirdPartyNotices.txt"
test -s "$app/Assets.car"
test "$(plutil -extract CFBundleIcons.CFBundlePrimaryIcon.CFBundleIconName raw "$app/Info.plist")" = AppIcon
