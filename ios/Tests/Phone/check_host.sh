#!/bin/bash
set -euo pipefail
cd "$(dirname "$0")/../../.."
scratch="$PWD/ios/build/phone-tests"
swift build --package-path ios --scratch-path "$scratch" -c release --product ArchiveChecks
release="$scratch/release"
swiftc -target "$(uname -m)-apple-macosx13.0" -parse-as-library -swift-version 6 \
    -I "$release/Modules" ios/SkiMotion/Recording/{SessionWriter,DeviceStatus,SessionMarkers,MotionCapture,SensorCapture,AltitudeCapture}.swift \
    ios/Phone/Sources/*.swift ios/Tests/Phone/{PhoneTests,NoteChecks,TrialChecks,AccelerationChecks,SensorOptionsChecks,AltitudeOptionChecks,DeviceChecks,RecoveryChecks,MarkerChecks,IntervalChecks,RemovalChecks}.swift \
    "$release"/{SkiMotionArchive,ZIPFoundation}.build/*.o -o "$scratch/check"
"$scratch/check" "$@"
