#!/usr/bin/env bash
# Takes one manual listing through to a finished fit. Needs a running `make up-fake`.
# With kept data a finished drape is reused, so only an empty storage volume really tests the worker.
set -euo pipefail
api="${API_URL:-http://localhost:8000}"

post() { curl -sS --fail-with-body -H 'content-type: application/json' "$api$1" -d "$2"; }
field() { python3 -c "import json, sys; print(json.load(sys.stdin)$1)"; }

listing=$(post /v1/listings/manual '{"garment_type": "tshirt", "sizes": {"M": {"pit_to_pit_cm": 52, "length_cm": 72, "shoulder_width_cm": 45, "sleeve_length_cm": 21}}}' | field '["id"]')
body=$(post /v1/bodies '{"preset_id": "neutral_average", "chest_circ_cm": 97}' | field '["id"]')
fit=$(post /v1/fits "{\"listing_id\": \"$listing\", \"body_id\": \"$body\", \"size\": \"M\"}")

ease=$(field '["ease"]["regions"]["chest"]["ease_cm"]' <<< "$fit")
[ "$ease" = 7.0 ] || { echo "Chest ease is $ease, expected 7.0"; exit 1; }

id=$(field '["id"]' <<< "$fit")
status=queued
for _ in $(seq 60); do
  fit=$(curl -sS --fail-with-body "$api/v1/fits/$id")
  status=$(field '["job"]["status"]' <<< "$fit")
  case "$status" in succeeded | failed) break ;; esac
  sleep 1
done
[ "$status" = succeeded ] || { echo "The drape did not succeed: $fit"; exit 1; }

for file in garment.glb body.glb vertex_data.bin; do
  size=$(curl -sS --fail -o /dev/null -w '%{size_download}' "$api/v1/fits/$id/files/$file")
  [ "$size" -gt 0 ] || { echo "$file is empty"; exit 1; }
done
echo "Listing, body, ease, drape and files all work"
