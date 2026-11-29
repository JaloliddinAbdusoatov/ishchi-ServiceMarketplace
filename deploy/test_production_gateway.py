"""Offline BuildKit network namespace, existing nginx image, ephemeral TLS and loopback only."""
import argparse
from pathlib import Path
import re
import secrets
import shutil
import subprocess
from tempfile import TemporaryDirectory

import pytest

from check_config import check as check_deploy_config
from production_secrets import connector_config

ROOT = Path(__file__).resolve().parent
REPO_ROOT = ROOT.parent
PROBE = """set -eu
token="${TEST_CONNECTOR_TOKEN:?missing token}"
# Negative proof: old nginx.conf without sufficient map_hash_bucket_size fails on a realistic 48-hex key.
if [ "${#token}" -ge 48 ]; then
    sed '/map_hash_bucket_size/d' /etc/nginx/nginx.conf > /tmp/nginx-old.conf
    if nginx -t -c /tmp/nginx-old.conf 2>/tmp/nginx-old.err; then
        echo "Expected old nginx.conf without map_hash_bucket_size to fail on 48-hex key" >&2
        exit 1
    fi
    grep -q "map_hash_bucket_size" /tmp/nginx-old.err
    rm -f /tmp/nginx-old.conf /tmp/nginx-old.err
fi

nginx -t
nginx
trap 'nginx -s quit' EXIT
url=https://127.0.0.1:8443/api/v1/auth/login/
# The fixture certificate has only an IP SAN. Reject it for a different DNS identity.
if curl --noproxy '*' --silent --cacert /run/secrets/tls_certificate --resolve wrong.invalid:8443:127.0.0.1 https://wrong.invalid:8443/; then exit 1; else test "$?" = 60; fi
probe() {
    curl --noproxy '*' --cacert /run/secrets/tls_certificate --max-time 2 --silent --output /dev/null --write-out '%{http_code}' --interface "$1" -H "Host: $2" -H "CF-Connecting-IP: $3" -H 'X-Real-IP: 198.51.100.200' -H 'X-Forwarded-For: 198.51.100.200' "$url"
}
# Wrong private Host, wrong connector peer, invalid client IP rejected.
test "$(probe 127.0.0.1 wrong.invalid 192.0.2.10 || true)" = 000
test "$(probe 127.0.0.2 "${token}.invalid" 192.0.2.10 || true)" = 000
test "$(probe 127.0.0.1 "${token}.invalid" invalid || true)" = 000
# Protected media paths remain denied even with valid connector peer and Host.
for media_path in /media/chat/test.txt /media/orders/test.txt /media/other/test.txt; do
    test "$(curl --noproxy '*' --cacert /run/secrets/tls_certificate --max-time 2 --silent --output /dev/null --write-out '%{http_code}' --interface 127.0.0.1 -H "Host: ${token}.invalid" -H 'CF-Connecting-IP: 192.0.2.10' "https://127.0.0.1:8443${media_path}")" = 404
done
# Independent client rate limits using overwritten CF-Connecting-IP (spoofed X-Real-IP/X-Forwarded-For ignored).
for i in $(seq 1 11); do test "$(probe 127.0.0.1 "${token}.invalid" 192.0.2.10)" = 502; done
test "$(probe 127.0.0.1 "${token}.invalid" 192.0.2.10)" = 429
test "$(probe 127.0.0.1 "${token}.invalid" 192.0.2.11)" = 502
echo "PASS nginx TLS, connector-only headers, protected media denial, and independent client limits (token_len=${#token})"
"""


def test_connector_config_realistic_48hex_token_and_short_fixture():
    short_cfg = connector_config("127.0.0.1", "fixture")
    assert '"127.0.0.1|fixture.invalid" 1;' in short_cfg

    token = secrets.token_hex(24)
    assert re.fullmatch(r"[0-9a-f]{48}", token)
    realistic_cfg = connector_config("127.0.0.1", token)
    expected_key = f"127.0.0.1|{token}.invalid"
    assert len(expected_key) == 66
    assert f'"{expected_key}" 1;' in realistic_cfg


@pytest.mark.parametrize("bad_peer", ["0.0.0.0", "::", "224.0.0.1", "fe80::1%eth0", "not-an-ip"])
def test_connector_config_rejects_invalid_peers(bad_peer):
    with pytest.raises(ValueError):
        connector_config(bad_peer, secrets.token_hex(24))


@pytest.mark.parametrize("replacement", ["", "map_hash_bucket_size 64;"])
def test_check_config_rejects_missing_or_small_map_hash_bucket_size(tmp_path, replacement):
    files = (
        "deploy/compose.production.yml", "deploy/nginx.conf.example", "deploy/redis/redis.conf.example",
        "deploy/redis/users.acl.example", "backend/Dockerfile", "frontend/Dockerfile",
        "backend/.dockerignore", "frontend/.dockerignore", "backend/config/gunicorn.py",
    )
    for rel in files:
        dest = tmp_path / rel
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_text((REPO_ROOT / rel).read_text(encoding="utf-8"), encoding="utf-8")
    nginx = tmp_path / "deploy/nginx.conf.example"
    nginx.write_text(nginx.read_text(encoding="utf-8").replace("map_hash_bucket_size 128;", replacement), encoding="utf-8")
    with pytest.raises(AssertionError):
        check_deploy_config(tmp_path)


def test_check_config_rejects_enabled_gunicorn_control_socket(tmp_path):
    files = (
        "deploy/compose.production.yml", "deploy/nginx.conf.example", "deploy/redis/redis.conf.example",
        "deploy/redis/users.acl.example", "backend/Dockerfile", "frontend/Dockerfile",
        "backend/.dockerignore", "frontend/.dockerignore", "backend/config/gunicorn.py",
    )
    for rel in files:
        dest = tmp_path / rel
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_text((REPO_ROOT / rel).read_text(encoding="utf-8"), encoding="utf-8")
    gunicorn = tmp_path / "backend/config/gunicorn.py"
    gunicorn.write_text(gunicorn.read_text(encoding="utf-8").replace("control_socket_disable = True", ""), encoding="utf-8")
    with pytest.raises(AssertionError):
        check_deploy_config(tmp_path)


def main():
    args = argparse.ArgumentParser()
    args.add_argument("--image", required=True)
    args.add_argument("--openssl", required=True)
    opts = args.parse_args()
    docker = ["docker", "--context", "desktop-linux"]
    image_id = subprocess.check_output(docker + ["image", "inspect", "--format", "{{.Id}}", opts.image], text=True).strip()
    tokens = [("short-fixture", "fixture"), ("realistic-48hex", secrets.token_hex(24))]
    for label, token in tokens:
        with TemporaryDirectory() as name:
            folder = Path(name)
            shutil.copyfile(ROOT / "nginx.conf.example", folder / "nginx.conf")
            (folder / "connector_config").write_text(connector_config("127.0.0.1", token), encoding="ascii")
            (folder / "probe.sh").write_bytes(PROBE.encode())
            subprocess.run([opts.openssl, "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-days", "1",
                            "-subj", "/CN=localhost", "-addext", "subjectAltName=IP:127.0.0.1",
                            "-out", "tls_certificate", "-keyout", "tls_key"], cwd=folder, check=True, capture_output=True)
            # Fixture files exist only in this build context. Secret mounts never enter image layers.
            recipe = (
                f"FROM {opts.image}\nCOPY nginx.conf /etc/nginx/nginx.conf\nCOPY probe.sh /tmp/probe.sh\n"
                f"ENV TEST_CONNECTOR_TOKEN={token}\n"
                "RUN --mount=type=secret,id=tls_certificate,uid=101,required=true "
                "--mount=type=secret,id=tls_key,uid=101,required=true "
                "--mount=type=secret,id=connector_config,uid=101,required=true sh /tmp/probe.sh\n"
            )
            (folder / "Dockerfile").write_text(recipe)
            (folder / ".dockerignore").write_text("tls_*\nconnector_config\n")
            cmd = docker + ["build", "--network=none", "--pull=false", "--no-cache", "--progress=plain"]
            for secret in ("tls_certificate", "tls_key", "connector_config"):
                cmd.extend(["--secret", f"id={secret},src={secret}"])
            subprocess.run(cmd + ["."], cwd=folder, check=True)
            print("Tested gateway base", label, image_id)


if __name__ == "__main__":
    main()
