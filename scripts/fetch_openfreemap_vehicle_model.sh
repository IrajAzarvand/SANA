#!/usr/bin/env bash
set -Eeuo pipefail

ROOT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)"
MODEL_FILE="$ROOT_DIR/sana-map/src/providers/realistic-modern-car.glb"
MODEL_URL="https://cdn.mint.gg/owned-artifacts/a60a5a2cef62fb81063937cdadca51d8dce06bd6f2336c466f22bbfd9282a922"
EXPECTED_SIZE=1881256
EXPECTED_SHA256=f9ff19ad40c8a066aa0575dc37795ea4697f9d066098d2f56a6afaedd918542a

validate_model() {
    local file="$1"
    [[ -f "$file" ]] || return 1
    [[ "$(stat -c '%s' "$file")" == "$EXPECTED_SIZE" ]] || return 1
    [[ "$(head -c 4 "$file")" == "glTF" ]] || return 1
    [[ "$(od -An -tu4 -j4 -N4 "$file" | tr -d ' ')" == "2" ]] || return 1
    [[ "$(od -An -tu4 -j8 -N4 "$file" | tr -d ' ')" == "$EXPECTED_SIZE" ]] || return 1
    [[ "$(sha256sum "$file" | cut -d ' ' -f1)" == "$EXPECTED_SHA256" ]] || return 1
}

if validate_model "$MODEL_FILE"; then
    exit 0
fi

echo "Downloading the approved CC0 OpenFreeMap vehicle model..."
mkdir -p "$(dirname "$MODEL_FILE")"
MODEL_TMP="$MODEL_FILE.part"
trap 'rm -f "$MODEL_TMP"' EXIT
rm -f "$MODEL_TMP"

curl --fail --location --silent --show-error \
    --retry 3 --retry-delay 2 --connect-timeout 20 --max-time 180 \
    "$MODEL_URL" -o "$MODEL_TMP"

validate_model "$MODEL_TMP" ||
    { echo "Downloaded vehicle model failed GLB validation." >&2; exit 1; }

mv -f "$MODEL_TMP" "$MODEL_FILE"
trap - EXIT
echo "The local OpenFreeMap vehicle model is ready."
echo "Vehicle model SHA-256: $(sha256sum "$MODEL_FILE" | cut -d ' ' -f1)"
