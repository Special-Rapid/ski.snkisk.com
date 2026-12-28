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
    if 26 <= version[0] <= major:
        devices.extend((version, d["name"], d["udid"]) for d in items
                       if d["name"].startswith("iPhone") and d["isAvailable"])
if not devices:
    raise SystemExit("No compatible iPhone simulator running iOS 26 or newer")
version, name, udid = max(devices)
print("Testing", name, "on iOS", ".".join(map(str, version)), file=sys.stderr)
print(udid)' "$(xcrun --sdk iphonesimulator --show-sdk-version)")
xcrun simctl bootstatus "$simulator" -b
xcodebuild -project ios/Phone/SkiMotion.xcodeproj -scheme SkiMotion \
    -destination "platform=iOS Simulator,id=$simulator" -derivedDataPath "$build" \
    -parallel-testing-enabled NO test
app="$build/Build/Products/Debug-iphonesimulator/SkiMotion.app"
bash ios/Tests/Phone/check_app.sh "$app" iphonesimulator
