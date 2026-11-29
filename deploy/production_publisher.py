"""Owner prepares canonical bytes, signs offline, then imports the detached signature."""
import argparse
import base64
from datetime import datetime, timedelta, timezone
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import tempfile

from ishchi_paths import PROD_BACKUPS, PROD_SECRETS, PROD_TRUST, assert_no_reparse_point
from local_backup import exclusive_lock, require_private_acl
from production_secrets import resolve_openssl

SCOPES = {"runtime": ["database.connect", "redis.cache", "redis.lock"],
          "migration": ["database.connect", "database.migrate"], "backup": ["database.backup"]}
ROLES = {"runtime": "ishchi_prod_app", "migration": "ishchi_prod_migrator", "backup": "ishchi_prod_backup"}


def canonical(doc):
    return json.dumps(doc, sort_keys=True, separators=(",", ":")).encode("ascii")


def payload(purpose, start, end, secrets, trust):
    if start.utcoffset() != timedelta(0) or end.utcoffset() != timedelta(0):
        raise ValueError("Use explicit UTC times")
    maximum = timedelta(minutes=30) if purpose == "migration" else timedelta(days=7)
    if not timedelta(0) < end - start <= maximum:
        raise ValueError("Invalid authorization duration")
    release = (trust / "release").read_text("ascii").strip()
    refs = release.split("|")
    if len(refs) != 2 or not all(re.fullmatch(r"[a-z0-9./:_-]+@sha256:[a-f0-9]{64}", ref) for ref in refs):
        raise ValueError("Expected approved registry digest pair")
    floor = int((trust / f"min_generation.{purpose}").read_text("ascii"))
    if not 1 <= floor < 10**12:
        raise ValueError("Invalid generation floor")
    targets = {"database": {"host": "postgres-production", "port": "5432",
                            "dbname": "ishchi_marketplace_production", "user": ROLES[purpose]}}
    doc = {"purpose": purpose, "deployment": "ishchi-production/emotionflow.uz", "release": release,
           "operations": SCOPES[purpose], "targets": targets, "not_before": start.isoformat(),
           "expires_at": end.isoformat(), "generation": floor + 1}
    if purpose == "runtime":
        targets["redis"] = {"host": "redis-production", "port": 6379, "database": 0, "user": "ishchi_prod_cache"}
    if purpose == "backup":
        recipient = (secrets / "backup-recipient").read_text("ascii").strip()
        if not re.fullmatch(r"age1[0-9a-z]{58}", recipient):
            raise ValueError("Invalid backup recipient")
        doc["backup"] = {"recipient": recipient, "destination": PROD_BACKUPS.as_posix(),
                         "media_volume": "ishchi-production_media"}
    return doc


def replace(path, data):
    assert_no_reparse_point(path)
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as stage:
        stage.write(data)
        stage.flush()
        os.fsync(stage.fileno())
    os.replace(stage.name, path)


def publish(raw, signature, ssl, secrets, trust):
    doc = json.loads(raw)
    purpose = doc["purpose"]
    if purpose not in SCOPES:
        raise ValueError("Unknown purpose")
    start, end = (datetime.fromisoformat(doc[k]) for k in ("not_before", "expires_at"))
    directory = secrets / (purpose + "-approval")
    for path in (directory, trust, trust / "owner.pem", trust / "release", trust / f"min_generation.{purpose}"):
        assert_no_reparse_point(path)
        require_private_acl(path)
    with exclusive_lock(secrets / f"{purpose}.publish.lock"):
        if canonical(payload(purpose, start, end, secrets, trust)) != raw or not start <= datetime.now(timezone.utc) < end:
            raise ValueError("Stale, inactive or unexpected signed payload")
        with tempfile.TemporaryDirectory() as tmp:
            sig = Path(tmp) / "signature"
            sig.write_bytes(signature)
            subprocess.run([ssl, "dgst", "-sha256", "-verify", trust / "owner.pem", "-signature", sig],
                           input=raw, capture_output=True, check=True, timeout=10)
        envelope = canonical({"version": 2, "generation": doc["generation"], "payload": raw.decode("ascii"),
                              "payload_sha256": hashlib.sha256(raw).hexdigest(),
                              "signature_b64": base64.b64encode(signature).decode("ascii")})
        replace(trust / f"min_generation.{purpose}", str(doc["generation"]).encode("ascii"))
        replace(directory / "ticket.json", envelope)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="action", required=True)
    prep = sub.add_parser("prepare")
    prep.add_argument("purpose", choices=SCOPES)
    prep.add_argument("start", type=datetime.fromisoformat)
    prep.add_argument("end", type=datetime.fromisoformat)
    prep.add_argument("output", type=Path)
    send = sub.add_parser("publish")
    send.add_argument("payload", type=Path)
    send.add_argument("signature", type=Path)
    send.add_argument("--openssl")
    args = parser.parse_args()
    if args.action == "prepare":
        raw = canonical(payload(args.purpose, args.start, args.end, PROD_SECRETS, PROD_TRUST))
        with args.output.open("xb") as out:
            out.write(raw)
    else:
        publish(args.payload.read_bytes(), args.signature.read_bytes(), resolve_openssl(args.openssl), PROD_SECRETS, PROD_TRUST)
