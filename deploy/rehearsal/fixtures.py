"""Approved rehearsal-only Windows fixture issuer. Keep authority files outside all container mounts."""
import argparse
import base64
from datetime import datetime, timedelta, timezone
import hashlib
import json
import os
from pathlib import Path
import secrets
import subprocess
import time
import uuid

from ishchi_paths import (
    REHEARSAL_V3_AUTHORITY,
    REHEARSAL_V3_BACKUPS,
    REHEARSAL_V3_SECRETS,
    REHEARSAL_V3_TRUST,
)
from local_backup import exclusive_lock, require_private_acl, restrict_new_directory
import production_secrets as material

ROOT = REHEARSAL_V3_SECRETS
TRUST = REHEARSAL_V3_TRUST
AUTH = REHEARSAL_V3_AUTHORITY
DEFAULT_OPENSSL = material.DEFAULT_OPENSSL

PKI_GROUPS = (
    ("pg", "postgres-ca.pem", [("postgres", "postgres-rehearsal-v3")]),
    ("redis", "redis-ca.pem", [("redis", "redis-rehearsal-v3")]),
    ("gateway", "origin-ca.pem", [("tls", "rehearsal-v3.invalid")]),
    ("suite", "suite_ca", [("suite_pg", "postgres-suite-v3"), ("suite_redis", "redis-suite-v3")]),
    ("restore", "restore_ca", [("restore", "postgres-restore-v3")]),
)


def checked(*cmd):
    result = subprocess.run(cmd, stdin=subprocess.DEVNULL, capture_output=True, timeout=60)
    if result.returncode:
        raise ValueError("Synthetic PKI/tool command failed")
    return result.stdout


def resolve_openssl(openssl=None):
    return material.resolve_openssl(openssl)


def leaf_paths(secrets_root, stem):
    main = stem in ("postgres", "redis", "tls")
    return tuple(secrets_root / (stem + s) for s in ((".key", ".crt") if main else ("_key", "_cert")))


def iter_pki_chains(secrets_root=ROOT):
    root = Path(secrets_root)
    for group, ca_name, leaves in PKI_GROUPS:
        ca_path = root / ca_name
        for stem, host in leaves:
            key_path, crt_path = leaf_paths(root, stem)
            yield group, host, ca_path, crt_path, key_path


def generate_pki(openssl, secrets_root, auth_root, *, ca_days=2, leaf_days=1):
    """Generate the five isolated rehearsal CAs and six serverAuth leaves with strict X.509 profiles."""
    ssl_bin = resolve_openssl(openssl)
    s_root = Path(secrets_root)
    a_root = Path(auth_root)
    for group, public, leaves in PKI_GROUPS:
        cakey = a_root / f"{group}-ca.key"
        ca_path = s_root / public
        checked(
            ssl_bin, "req", "-x509", "-newkey", "rsa:3072", "-nodes", "-sha256",
            "-days", str(ca_days),
            "-set_serial", str(secrets.randbits(120) + 1),
            "-subj", f"/CN=ISHCHI rehearsal-v3 {group}",
            "-addext", "basicConstraints=critical,CA:TRUE",
            "-addext", "keyUsage=critical,keyCertSign,cRLSign",
            "-addext", "subjectKeyIdentifier=hash",
            "-addext", "authorityKeyIdentifier=keyid:always,issuer",
            "-keyout", str(cakey), "-out", str(ca_path),
        )
        for stem, host in leaves:
            key, crt = leaf_paths(s_root, stem)
            csr = a_root / f"{stem}.csr"
            extensions = a_root / f"{stem}.ext"
            extensions.write_text(
                "\n".join([
                    "basicConstraints=critical,CA:FALSE",
                    "keyUsage=critical,digitalSignature,keyEncipherment",
                    "extendedKeyUsage=serverAuth",
                    "subjectKeyIdentifier=hash",
                    "authorityKeyIdentifier=keyid,issuer",
                    f"subjectAltName=DNS:{host}",
                ]) + "\n",
                encoding="ascii",
            )
            checked(
                ssl_bin, "req", "-newkey", "rsa:2048", "-nodes", "-sha256",
                "-subj", f"/CN={host}", "-keyout", str(key), "-out", str(csr),
            )
            checked(
                ssl_bin, "x509", "-req", "-sha256", "-in", str(csr),
                "-CA", str(ca_path), "-CAkey", str(cakey),
                "-set_serial", str(secrets.randbits(120) + 1),
                "-days", str(leaf_days), "-extfile", str(extensions), "-out", str(crt),
            )
    return verify_pki_chains(ssl_bin, s_root)


def verify_pki_chains(openssl=None, secrets_root=ROOT):
    """Fail-closed strict X.509 verification across all six rehearsal TLS chains."""
    ssl_bin = resolve_openssl(openssl)
    root = Path(secrets_root)
    if root.is_symlink() or root.is_junction() or not root.is_dir():
        raise ValueError("Missing or unsafe rehearsal secrets directory")
    verified = []
    for group, host, ca_path, crt_path, key_path in iter_pki_chains(root):
        material.verify_pki_chain(ssl_bin, ca_path=ca_path, crt_path=crt_path, key_path=key_path, hostname=host)
        verified.append((group, host, ca_path.name, crt_path.name))
    if len(verified) != 6:
        raise ValueError("Expected all six PKI chains to be verified")
    return verified


def setup(ssl, age_keygen):
    if material.ROOT != ROOT or material.TRUST != TRUST or any(p.exists() for p in (ROOT, TRUST, AUTH)):
        raise ValueError("Require fresh rehearsal directories and the rendered module")
    for directory in (AUTH, TRUST):
        directory.mkdir(exist_ok=False)
        restrict_new_directory(directory)
        require_private_acl(directory)
    material.initialize("127.0.0.1")  # Synthetic connector in backend/gateway loopback namespace.
    for slot in ("suite_bootstrap", "restore_bootstrap", "suite_pg_password", "suite_redis_password"):
        (ROOT / slot).write_text(secrets.token_hex(32))
    generate_pki(ssl, ROOT, AUTH)
    checked(ssl, "genpkey", "-algorithm", "EC", "-pkeyopt", "ec_paramgen_curve:P-256", "-out", AUTH / "signer.key")
    checked(ssl, "pkey", "-in", AUTH / "signer.key", "-pubout", "-out", TRUST / "owner.pem")
    checked(age_keygen, "-o", AUTH / "age.identity")
    (ROOT / "backup-recipient").write_bytes(checked(age_keygen, "-y", AUTH / "age.identity").strip())
    acl = (ROOT / "users.acl").read_text().replace("ishchi_rh3_cache", "ishchi_rh3_suite").replace("~ishchi:rehearsal-v3:*", "~ishchi-sprint2-*")
    old_hash = hashlib.sha256((ROOT / "redis_password").read_bytes()).hexdigest()
    suite_hash = hashlib.sha256((ROOT / "suite_redis_password").read_bytes()).hexdigest()
    if old_hash not in acl:
        raise ValueError("Unexpected source ACL")
    (ROOT / "suite_acl").write_text(acl.strip().replace(old_hash, suite_hash) + " +scan\n")
    material.initialize_trust_floors(TRUST)


def approved_release(ssl, now, until):
    payload = (AUTH / "scope-b.json").read_bytes()
    subprocess.run(
        [ssl, "dgst", "-sha256", "-verify", TRUST / "owner.pem", "-signature", AUTH / "scope-b.sig"],
        input=payload, check=True, capture_output=True, timeout=10,
    )
    window = json.loads(payload)
    release = (TRUST / "release").read_text().strip()
    if (
        window["operation"] != "scope-b.fixture-issuance"
        or window["deployment"] != "ishchi-rehearsal-v3/rehearsal-v3.invalid"
        or not release or window["release"] != release
    ):
        raise ValueError("Scope B approval identity mismatch")
    start, limit = (datetime.fromisoformat(window[k]) for k in ("not_before", "expires_at"))
    if (
        any(value.utcoffset() != timedelta(0) for value in (start, limit, until))
        or not start <= now < until <= limit or limit - start > timedelta(hours=4)
    ):
        raise ValueError("Outside owner-approved UTC window")
    return release


def _next_generation(auth_root, purpose):
    counter_path = Path(auth_root) / f"{purpose}.generation"
    current = int(counter_path.read_text(encoding="ascii").strip()) if counter_path.exists() else 0
    nxt = current + 1
    tmp = Path(auth_root) / f"{purpose}.generation.tmp"
    tmp.write_text(str(nxt), encoding="ascii")
    tmp.replace(counter_path)
    return nxt


def _build_atomic_envelope(ssl, signer_key, payload_dict, generation):
    signed_payload = {**payload_dict, "generation": generation}
    payload_text = json.dumps(signed_payload, sort_keys=True, separators=(",", ":"))
    payload_bytes = payload_text.encode("utf-8")
    sig = subprocess.run(
        [ssl, "dgst", "-sha256", "-sign", str(signer_key)],
        input=payload_bytes, check=True, capture_output=True, timeout=10,
    ).stdout
    envelope = {
        "version": 2,
        "generation": generation,
        "payload": payload_text,
        "payload_sha256": hashlib.sha256(payload_bytes).hexdigest(),
        "signature_b64": base64.b64encode(sig).decode("ascii"),
    }
    return json.dumps(envelope, sort_keys=True, separators=(",", ":")).encode("utf-8")


def issue(ssl, purpose, until):
    now = datetime.now(timezone.utc)
    verify_pki_chains(ssl, ROOT)
    release = approved_release(ssl, now, until)
    if purpose == "migration" and (until - now).total_seconds() > 1800:
        raise ValueError("Migration ticket maximum is 30 minutes")
    if material.ROOT != ROOT:
        raise ValueError("Rendered rehearsal tool required")
    pg = {
        "host": "postgres-rehearsal-v3",
        "dbname": "ishchi_marketplace_rehearsal_v3",
        "port": "5432",
        "user": "ishchi_rh3_" + {"runtime": "app", "migration": "migrator", "backup": "backup"}[purpose],
    }
    doc = {
        "deployment": "ishchi-rehearsal-v3/rehearsal-v3.invalid",
        "purpose": purpose,
        "release": release,
        "not_before": now.isoformat(),
        "expires_at": until.isoformat(),
        "targets": {"database": pg},
    }
    doc["operations"] = {
        "runtime": ["database.connect", "redis.cache", "redis.lock"],
        "migration": ["database.connect", "database.migrate"],
        "backup": ["database.backup"],
    }[purpose]
    if purpose == "runtime":
        doc["targets"]["redis"] = {"host": "redis-rehearsal-v3", "port": 6379, "database": 0, "user": "ishchi_rh3_cache"}
    if purpose == "backup":
        doc["backup"] = {
            "recipient": (ROOT / "backup-recipient").read_text().strip(),
            "destination": REHEARSAL_V3_BACKUPS.as_posix(),
            "media_volume": "ishchi-rehearsal-v3_media",
        }
    directory = ROOT / (purpose + "-approval")
    generations = directory / "generations"
    generations.mkdir(exist_ok=True)
    with exclusive_lock(AUTH / f"{purpose}.publish.lock"):
        floor_file = TRUST / f"min_generation.{purpose}"
        if floor_file.is_symlink() or floor_file.is_junction():
            raise ValueError("Unsafe generation floor symlink or junction")
        current_floor = int(floor_file.read_text(encoding="ascii").strip()) if floor_file.is_file() else 0
        generation = max(_next_generation(AUTH, purpose), current_floor + 1)
        envelope_bytes = _build_atomic_envelope(ssl, AUTH / "signer.key", doc, generation)
        immutable = generations / f"ticket-g{generation:08d}-{uuid.uuid4().hex[:8]}.json"
        with immutable.open("xb") as out:
            out.write(envelope_bytes)
            out.flush()
            os.fsync(out.fileno())
        stage = directory / f"ticket.json.stage.{uuid.uuid4().hex[:8]}"
        with stage.open("xb") as out:
            out.write(envelope_bytes)
            out.flush()
            os.fsync(out.fileno())
        # Durable security commit point: advance purpose floor BEFORE activating newer ticket.
        if generation > current_floor:
            floor_stage = TRUST / f"min_generation.{purpose}.stage.{uuid.uuid4().hex[:8]}"
            with floor_stage.open("xb") as out:
                out.write(str(generation).encode("ascii"))
                out.flush()
                os.fsync(out.fileno())
            floor_stage.replace(floor_file)
        for attempt in range(20):
            try:
                stage.replace(directory / "ticket.json")
                break
            except PermissionError:
                if os.name != "nt" or attempt == 19:
                    raise
                time.sleep(0.002)

    for kind, target, operations in (
        ("pg", {"host": "postgres-suite-v3", "port": "5432", "dbname": "ishchi_marketplace_sprint1_rehearsal_v3",
                "user": "ishchi_rh3_suite"}, ["connect", "test_schema"]),
        ("redis", {"host": "redis-suite-v3", "port": 6379, "database": 0, "user": "ishchi_rh3_suite"}, ["cache", "cache_test"]),
    ):
        if purpose == "runtime":
            ticket = {
                "target": target, "operations": operations, "disposable": True,
                "expires_at": until.isoformat(), "approved_by": "owner-approved-rehearsal-suite",
            }
            (ROOT / ("suite_" + kind + "_ticket")).write_text(json.dumps(ticket))


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--openssl", required=True)
    sub = p.add_subparsers(dest="mode", required=True)
    sub.add_parser("setup").add_argument("--age-keygen", required=True)
    signer = sub.add_parser("issue")
    signer.add_argument("purpose", choices=["runtime", "migration", "backup"])
    signer.add_argument("until", type=datetime.fromisoformat)
    verifier = sub.add_parser("verify-pki")
    verifier.add_argument("--secrets-dir", default=str(ROOT))
    args = p.parse_args()
    if args.mode == "setup":
        setup(args.openssl, args.age_keygen)
    elif args.mode == "issue":
        issue(args.openssl, args.purpose, args.until)
    else:
        verify_pki_chains(args.openssl, Path(args.secrets_dir))
        print("PASS strict PKI verification (6 chains)")
