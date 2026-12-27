#!/usr/bin/env bash
# Refresh the local MaxMind GeoLite2 databases (City + ASN).
# Reads MAXMIND_LICENSE_KEY from .env. Public download from MaxMind only —
# no device/IP data leaves the host. Run monthly (cron) then vector reloads.
set -euo pipefail
cd "$(dirname "$0")/.."
if [ -f .env ]; then set -a; . ./.env; set +a; fi
KEY="${MAXMIND_LICENSE_KEY:-}"
if [ -z "$KEY" ]; then echo "MAXMIND_LICENSE_KEY not set in .env" >&2; exit 1; fi
GEO=vector/geo; mkdir -p "$GEO"
TMP="$(mktemp -d)"; trap 'rm -rf "$TMP"' EXIT
for ed in GeoLite2-City GeoLite2-ASN; do
  echo "Fetching $ed ..."
  url="https://download.maxmind.com/app/geoip_download?edition_id=${ed}&license_key=${KEY}&suffix=tar.gz"
  if curl -fsSL --max-time 300 -o "$TMP/$ed.tar.gz" "$url"; then
    tar xzf "$TMP/$ed.tar.gz" -C "$TMP"
    find "$TMP" -name "${ed}.mmdb" -exec cp {} "$GEO/" \;
    echo "  -> $GEO/${ed}.mmdb ($(stat -c%s "$GEO/${ed}.mmdb") bytes)"
  else
    echo "  !! download failed for $ed; keeping existing file" >&2
  fi
done
if docker compose ps --status running vector 2>/dev/null | grep -q vector; then
  echo "Reloading vector..."
  docker compose restart vector
else
  echo "vector not running yet — DBs staged; they load on 'docker compose up'."
fi
echo "Done."
