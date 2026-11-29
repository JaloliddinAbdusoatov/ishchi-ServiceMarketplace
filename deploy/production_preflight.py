"""Read-only release and host preflight. Offline mode reads repository templates only."""
import argparse
import json
import os
from pathlib import Path
import re
import subprocess

from check_config import ROOT, check
from ishchi_paths import PROD_ROOT, PROD_SECRETS, PROD_TRUST, assert_no_reparse_point, validate_exact_directory
import production_secrets

SECRETS_ROOT = PROD_SECRETS
TRUST_ROOT = PROD_TRUST


def run(*command):
    result = subprocess.run(command, capture_output=True, cwd=ROOT, text=True, timeout=30)
    if result.returncode:
        raise RuntimeError("Preflight command failed: " + command[0])
    return result.stdout.strip()


def release_inputs(openssl=None):
    keys = {"DEPLOY_SECRETS_DIR", "DEPLOY_TRUST_DIR", "BACKEND_IMAGE", "FRONTEND_IMAGE", "POSTGRES_IMAGE", "REDIS_IMAGE"}
    if any(k in keys or k.startswith(("COMPOSE_", "DOCKER_")) for k in os.environ):
        raise ValueError("Clear shell Compose, Docker and release interpolation overrides")
    filename = SECRETS_ROOT / "release.env"
    values = {}
    for line in filename.read_text(encoding="ascii").splitlines():
        if line and not line.startswith("#"):
            key, value = line.split("=", 1)
            if key not in keys or key in values:
                raise ValueError("Unexpected release input")
            values[key] = value
    if set(values) != keys:
        raise ValueError("Unexpected release paths")
    validate_exact_directory(values["DEPLOY_SECRETS_DIR"], SECRETS_ROOT, require_forward_slashes=True)
    validate_exact_directory(values["DEPLOY_TRUST_DIR"], TRUST_ROOT, require_forward_slashes=True)
    for key in ("BACKEND_IMAGE", "FRONTEND_IMAGE", "POSTGRES_IMAGE", "REDIS_IMAGE"):
        if not re.fullmatch(r"[a-z0-9./:_-]+@sha256:[0-9a-f]{64}", values[key]):
            raise ValueError("An immutable reviewed image is required")
    if len({values[key] for key in keys if key.endswith("_IMAGE")}) != 4:
        raise ValueError("Expected four distinct image references")
    release = Path(values["DEPLOY_TRUST_DIR"], "release").read_text().strip()
    if release != values["BACKEND_IMAGE"] + "|" + values["FRONTEND_IMAGE"]:
        raise ValueError("Release trust does not match image pair")
    endpoint = json.loads(run("docker", "context", "inspect", "--format", "{{json .Endpoints.docker.Host}}", "desktop-linux"))
    if not endpoint.startswith("npipe://"):
        raise ValueError("Local Docker Desktop named pipe required")
    production_secrets.validate(openssl)
    return filename


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--release", action="store_true", help="Owner stage with external files")
    parser.add_argument("--openssl", default=None)
    parser.add_argument("--cosign", default="cosign", help="Verified owner-installed Cosign executable")
    args = parser.parse_args()
    check()
    envfile = release_inputs(args.openssl) if args.release else ROOT / "deploy/.env.example"
    if args.release:
        # The registry signing identity is separate from the application ticket signer.
        public_key = PROD_ROOT / "release-trust" / "cosign.pub"
        assert_no_reparse_point(public_key)
        production_secrets.require_private_acl(public_key)
        for line in envfile.read_text("ascii").splitlines():
            name, _, ref = line.partition("=")
            if name in {"BACKEND_IMAGE", "FRONTEND_IMAGE", "POSTGRES_IMAGE", "REDIS_IMAGE"}:
                run(args.cosign, "verify", "--key", str(public_key), ref)
    run(
        "docker", "--context", "desktop-linux", "compose", "--project-name", "ishchi-production",
        "--env-file", str(envfile), "-f", "deploy/compose.production.yml", "--profile", "operator", "config", "--quiet",
    )
    if os.name == "nt":
        script = (
            "$ErrorActionPreference='Stop'; $rows=Get-NetTCPConnection -State Listen; "
            "if ($rows | Where-Object LocalPort -eq 8443) {exit 1}"
        )
        run("powershell.exe", "-NoProfile", "-Command", script)
    print("PASS Compose isolation and initial gateway port check")


if __name__ == "__main__":
    main()
