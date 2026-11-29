"""Windows owner utility and strict X.509 PKI validator. Never touches existing directories on init."""
import argparse
import hashlib
import ipaddress
import os
from pathlib import Path
import secrets
import shutil
import ssl as py_ssl
import subprocess

from ishchi_paths import PROD_SECRETS, PROD_TRUST
from local_backup import require_private_acl, restrict_new_directory

ROOT = PROD_SECRETS
TRUST = PROD_TRUST
HERE = Path(__file__).resolve().parent
DEFAULT_OPENSSL = Path("C:/Program Files/Git/usr/bin/openssl.exe")
PASSWORDS = (
    "django", "runtime_password", "migration_password", "bootstrap_password",
    "redis_password", "backup_password", "manifest_key", "drill-bootstrap",
)


def resolve_openssl(openssl=None):
    """Resolve and validate the OpenSSL binary path without modifying trust files."""
    candidate = Path(openssl) if openssl else (DEFAULT_OPENSSL if DEFAULT_OPENSSL.is_file() else Path(shutil.which("openssl") or ""))
    if not str(candidate) or not candidate.is_file():
        raise ValueError("OpenSSL executable is required for strict PKI validation")
    return str(candidate)


def _check_regular_file(path):
    p = Path(path)
    if p.is_symlink() or p.is_junction() or not p.is_file():
        raise ValueError(f"Missing or unsafe PKI file: {p.name}")
    return p


def verify_python_ca_file(ca_path):
    """Verify a CA bundle is readable and supports Python VERIFY_X509_STRICT."""
    ca = _check_regular_file(ca_path)
    ctx = py_ssl.create_default_context(cafile=str(ca))
    if not (ctx.verify_flags & py_ssl.VERIFY_X509_STRICT):
        raise ValueError("Python SSLContext lacks VERIFY_X509_STRICT")
    return ctx


def verify_pki_chain(openssl, *, ca_path, crt_path, key_path, hostname):
    """Fail-closed strict X.509 validation (no -no_check_time, checks CA/leaf profiles, SAN, and key pairing)."""
    ssl_bin = resolve_openssl(openssl)
    ca = _check_regular_file(ca_path)
    crt = _check_regular_file(crt_path)
    key = _check_regular_file(key_path)

    def run(*args):
        result = subprocess.run([ssl_bin, *args], stdin=subprocess.DEVNULL, capture_output=True, timeout=15)
        if result.returncode:
            err = result.stderr.decode("utf-8", errors="replace").strip()
            raise ValueError(f"Certificate/key validation failed for {hostname}: {err or args[0]}")
        return result.stdout.decode("utf-8", errors="replace").strip()

    verify_out = run("verify", "-x509_strict", "-purpose", "sslserver", "-verify_hostname", hostname, "-CAfile", str(ca), str(crt))
    if not verify_out.endswith(": OK"):
        raise ValueError(f"Strict OpenSSL verify did not return OK for {hostname}")

    ca_text = run("x509", "-in", str(ca), "-text", "-noout")
    if (
        "X509v3 Basic Constraints: critical" not in ca_text
        or "CA:TRUE" not in ca_text
        or "X509v3 Key Usage: critical" not in ca_text
        or "Certificate Sign" not in ca_text
        or "CRL Sign" not in ca_text
        or "X509v3 Subject Key Identifier:" not in ca_text
    ):
        raise ValueError(f"CA certificate missing required critical RFC 5280 extensions for {hostname}")

    leaf_text = run("x509", "-in", str(crt), "-text", "-noout")
    if (
        "CA:FALSE" not in leaf_text
        or "TLS Web Server Authentication" not in leaf_text
        or f"DNS:{hostname}" not in leaf_text
    ):
        raise ValueError(f"Leaf certificate missing serverAuth/CA:FALSE/SAN profile for {hostname}")

    if run("x509", "-in", str(ca), "-fingerprint", "-sha256", "-noout") == run("x509", "-in", str(crt), "-fingerprint", "-sha256", "-noout"):
        raise ValueError(f"Leaf certificate must be distinct from CA for {hostname}")

    if run("x509", "-in", str(crt), "-pubkey", "-noout") != run("pkey", "-in", str(key), "-pubout"):
        raise ValueError(f"Certificate and private key mismatch for {hostname}")

    ctx = verify_python_ca_file(ca)
    try:
        ctx.load_cert_chain(certfile=str(crt), keyfile=str(key))
    except py_ssl.SSLError as exc:
        raise ValueError(f"Python SSLContext rejected cert/key pair for {hostname}") from exc
    return True


def connector_config(peer, token):
    address = ipaddress.ip_address(peer)
    if address.is_unspecified or address.is_multicast or "%" in peer:
        raise ValueError("A single observed connector peer is required")
    return (
        f"set_real_ip_from {address};\nreal_ip_header CF-Connecting-IP;\n"
        'map "$realip_remote_addr|$http_host" $connector_authorized {\n'
        f'    default 0;\n    "{address}|{token}.invalid" 1;\n}}\n'
    )


def initialize(peer):
    if os.name != "nt":
        raise RuntimeError("Windows owner account required")
    token = secrets.token_hex(24)
    config = connector_config(peer, token)
    ROOT.mkdir(exist_ok=False)
    restrict_new_directory(ROOT)
    require_private_acl(ROOT)
    for name in PASSWORDS:
        (ROOT / name).write_text(secrets.token_urlsafe(64), encoding="ascii")
    digest = hashlib.sha256((ROOT / "redis_password").read_bytes()).hexdigest()
    template = (HERE / "redis/users.acl.example").read_text()
    rules = [line for line in template.splitlines() if line.startswith("user ")]
    (ROOT / "users.acl").write_text("\n".join(rules).replace("off resetpass", "on #" + digest) + "\n")
    (ROOT / "connector.conf").write_text(config, encoding="ascii")
    for purpose in ("runtime", "migration", "backup"):
        (ROOT / (purpose + "-approval")).mkdir()
    (ROOT / "interlock").mkdir()
    print("Generated credentials. Supply independently issued TLS and release trust materials.")


def initialize_trust_floors(trust_dir=TRUST):
    """Initialize mandatory purpose-isolated generation floors on owner-managed trust directory."""
    for purpose in ("runtime", "migration", "backup"):
        floor = Path(trust_dir) / f"min_generation.{purpose}"
        if not floor.exists():
            stage = Path(trust_dir) / f"min_generation.{purpose}.stage"
            stage.write_text("1", encoding="ascii")
            stage.replace(floor)


def validate(openssl=None):
    ssl_bin = resolve_openssl(openssl)
    for directory in (ROOT, TRUST):
        if directory.is_symlink() or directory.is_junction():
            raise ValueError("Reparse point refused")
        require_private_acl(directory)
        for path in directory.rglob("*"):
            if path.is_symlink() or path.is_junction():
                raise ValueError("Reparse point refused")
            require_private_acl(path)
    expected_trust = {"owner.pem", "release", "min_generation.runtime", "min_generation.migration", "min_generation.backup"}
    if {p.name for p in TRUST.iterdir()} != expected_trust:
        raise ValueError("Trust directory must contain owner.pem, release, and purpose min_generation floors")
    for purpose in ("runtime", "migration", "backup"):
        val = (TRUST / f"min_generation.{purpose}").read_text(encoding="ascii").strip()
        if not val.isdigit() or int(val) < 1:
            raise ValueError(f"Invalid trust generation floor for {purpose}")
    values = [(ROOT / name).read_bytes() for name in PASSWORDS]
    if any(len(value) < 64 for value in values) or len(set(values)) != len(values):
        raise ValueError("Missing entropy length or duplicate credential")
    for stem, host, ca in (
        ("postgres", "postgres-production", "postgres-ca.pem"),
        ("redis", "redis-production", "redis-ca.pem"),
        ("tls", "emotionflow.uz", "origin-ca.pem"),
    ):
        verify_pki_chain(
            ssl_bin,
            ca_path=ROOT / ca,
            crt_path=ROOT / (stem + ".crt"),
            key_path=ROOT / (stem + ".key"),
            hostname=host,
        )
    print("PASS Windows ACL, credential separation and strict PKI checks")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    actions = parser.add_subparsers(dest="action", required=True)
    actions.add_parser("init").add_argument("--observed-peer", required=True)
    val = actions.add_parser("validate")
    val.add_argument("--openssl", default=None)
    args = parser.parse_args()
    if args.action == "init":
        initialize(args.observed_peer)
    else:
        validate(args.openssl)
