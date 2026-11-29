#!/bin/sh
# Synthetic connector only. Keep its private Host out of logs and process arguments.
set -eu
host=$(sed -n 's/.*"127\.0\.0\.1|\([0-9a-f]*\.invalid\)" 1;.*/\1/p' /run/secrets/connector_config)
test -n "$host"
probe() {
    printf 'Host: %s\n' "$host" | curl --noproxy '*' --silent --show-error --output /dev/null \
      --write-out '%{http_code}' --connect-timeout 3 --max-time 12 \
      --resolve rehearsal-v3.invalid:8443:127.0.0.1 --cacert /run/secrets/origin_ca \
      --interface "$1" -H @- -H 'CF-Connecting-IP: 192.0.2.7' -H 'X-Forwarded-For: 198.51.100.1' \
      https://rehearsal-v3.invalid:8443/api/v1/health/ready/
}
test "$(probe 127.0.0.1)" = 200
test "$(probe 127.0.0.2 2>/dev/null || true)" = 000
echo 'PASS synthetic connector boundary and readiness'
