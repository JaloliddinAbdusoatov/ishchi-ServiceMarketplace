"""Check owner-pinned local image IDs and strict 6-chain PKI without fetching or starting an image."""
import argparse
import os
from pathlib import Path
import re
import subprocess

from fixtures import verify_pki_chains
from ishchi_paths import REHEARSAL_V3_SECRETS, REHEARSAL_V3_TRUST

SECRETS_ROOT = REHEARSAL_V3_SECRETS
TRUST_ROOT = REHEARSAL_V3_TRUST


def release_inputs(openssl=None):
    keys = {"BACKEND_IMAGE", "FRONTEND_IMAGE", "SUITE_IMAGE"}
    if any(k in keys or k.startswith(("DOCKER_", "COMPOSE_")) for k in os.environ):
        raise ValueError("Clear Docker, Compose and image overrides first")
    path = SECRETS_ROOT / "release.env"
    pairs = [line.split("=", 1) for line in path.read_text().splitlines() if line and not line.startswith("#")]
    values = dict(pairs)
    if set(values) != keys or len(pairs) != 3:
        raise ValueError("Expected exactly three pinned rehearsal image IDs")
    for image in values.values():
        if not re.fullmatch(r"sha256:[0-9a-f]{64}", image):
            raise ValueError("Expected an immutable local image ID")
        actual = subprocess.check_output(["docker", "--context", "desktop-linux", "image", "inspect",
                                          "--format", "{{.Id}}", image], text=True).strip()
        if actual != image:
            raise ValueError("Local image mismatch")
    endpoint = subprocess.check_output(["docker", "context", "inspect", "desktop-linux", "--format",
                                        "{{.Endpoints.docker.Host}}"], text=True).strip()
    if endpoint != "npipe:////./pipe/dockerDesktopLinuxEngine":
        raise ValueError("Wrong Docker Desktop engine")
    if (TRUST_ROOT / "release").read_text().strip() != values["BACKEND_IMAGE"] + "|" + values["FRONTEND_IMAGE"]:
        raise ValueError("Wrong owner release pair")
    verify_pki_chains(openssl, SECRETS_ROOT)
    return path


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--openssl", default=None)
    args = parser.parse_args()
    release_inputs(args.openssl)
    print("PASS rehearsal release inputs and strict 6-chain PKI")
