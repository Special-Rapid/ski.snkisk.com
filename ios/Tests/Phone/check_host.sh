#!/bin/bash
set -euo pipefail
cd "$(dirname "$0")/../../.."
# Isolate each build so a previous toolchain's layout cannot affect detection.
scratch="$(mktemp -d "${TMPDIR:-/tmp}/ski-phone.XXXXXXXX")"
trap 'rm -r -- "$scratch" </dev/null' EXIT
swift build --package-path ios --scratch-path "$scratch" -c release --product ArchiveChecks
release="$scratch/release"
# The Swift Build engine emits one object per module alongside its swiftmodule.
# Native SwiftPM instead emits per-file objects and a shared Modules directory.
if [[ -d "$release/Modules" ]]; then
    modules="$release/Modules"
    objects=("$release"/{SkiMotionArchive,ZIPFoundation}.build/*.o)
else
    modules="$release"
    objects=("$release"/{SkiMotionArchive,ZIPFoundation}.o)
fi
for artifact in "$modules"/{SkiMotionArchive,ZIPFoundation}.swiftmodule "${objects[@]}"; do
    if [[ ! -e "$artifact" ]]; then
        echo "Missing SwiftPM build product ${artifact##*/}" >&2
        exit 1
    fi
done
swiftc -target "$(uname -m)-apple-macosx13.0" -parse-as-library -swift-version 6 \
    -I "$modules" ios/SkiMotion/Recording/{SessionWriter,DeviceStatus,SessionMarkers,MotionCapture,SensorCapture,AltitudeCapture,TravelWriter,TravelCapture}.swift \
    ios/Phone/Sources/*.swift ios/Tests/Phone/{PhoneTests,StartChecks,EstimateChecks,PresetChecks,NoteChecks,ConditionChecks,TrialChecks,AccelerationChecks,SensorOptionsChecks,AltitudeOptionChecks,TravelOptionChecks,DeviceChecks,RecoveryChecks,MarkerChecks,IntervalChecks,RemovalChecks}.swift \
    "${objects[@]}" -o "$scratch/check"
"$scratch/check" "$@"
