"""Operator checkpoint with fail-closed writer interlock and isolated restore preparation."""
import argparse
from contextlib import contextmanager
from datetime import datetime, timezone
import hashlib
import hmac
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import uuid

from ishchi_paths import PROD_BACKUPS, PROD_LEDGER, PROD_TRUST, assert_no_reparse_point
from local_backup import canonical, checksum, exclusive_lock, require_private_acl
from ops import database_target, restore_plan
from production_secrets import ROOT as SECRETS

ROOT = PROD_BACKUPS
INTERLOCK_FILE = SECRETS / "interlock" / "backup.lock"
REPO = Path(__file__).resolve().parents[1]
COMPOSE = [
    "docker", "--context", "desktop-linux", "compose", "--project-name", "ishchi-production",
    "--env-file", str(SECRETS / "release.env"), "-f", str(REPO / "deploy/compose.production.yml"),
]
KINDS = {"database": "dump", "media": "tar"}
RUNTIME_WRITER_ROLES = ("ishchi_prod_app", "ishchi_prod_migrator")


def manifest_mac(payload):
    key = (SECRETS / "manifest_key").read_bytes()
    if len(key) < 64:
        raise ValueError("Missing manifest key")
    return hmac.new(key, canonical(payload), hashlib.sha256).hexdigest()


def verify_quiesced_writers(*, check_db_sessions=True):
    """Fail closed if any writer container or runtime/migrator PostgreSQL session is active."""
    running = subprocess.check_output(COMPOSE + ["ps", "--services", "--status", "running"], text=True).split()
    unexpected = set(running) - {"postgres-production", "redis-production"}
    if unexpected or "postgres-production" not in running:
        raise ValueError(f"Expected only production DB/Redis running with writers quiesced; active={sorted(running)}")
    if check_db_sessions:
        roles_sql = ", ".join(f"'{r}'" for r in RUNTIME_WRITER_ROLES)
        sql = f"SELECT count(*) FROM pg_stat_activity WHERE usename IN ({roles_sql});"
        count_raw = subprocess.check_output(
            COMPOSE + ["exec", "-T", "-u", "postgres", "postgres-production", "psql", "-XAt", "-U", "postgres", "-d", "ishchi_marketplace_production", "-c", sql],
            text=True,
        ).strip()
        if count_raw != "0":
            raise ValueError(f"Active PostgreSQL writer sessions detected during backup: {count_raw}")


@contextmanager
def writer_interlock(stamp_hint, lock_path=INTERLOCK_FILE):
    """Acquire backup.lock via atomic O_CREAT|O_EXCL (open 'xb'); never overwrite an active lock."""
    path = Path(lock_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    assert_no_reparse_point(path.parent)
    if path.is_symlink() or path.is_junction():
        raise ValueError("Unsafe backup interlock symlink or junction refused")
    token = uuid.uuid4().hex
    lock_doc = {
        "operation": "database.backup",
        "checkpoint": stamp_hint,
        "token": token,
        "pid": os.getpid(),
        "started_at": datetime.now(timezone.utc).isoformat(),
    }
    try:
        with path.open("xb") as out:
            out.write(canonical(lock_doc))
            out.flush()
            os.fsync(out.fileno())
    except FileExistsError as exc:
        raise ValueError("Existing backup interlock present; resolve interrupted maintenance state before proceeding") from exc
    try:
        yield token
    finally:
        if path.is_file() and not path.is_symlink() and not path.is_junction():
            try:
                current = json.loads(path.read_bytes().decode("utf-8"))
                if isinstance(current, dict) and current.get("token") == token:
                    path.unlink()
            except (OSError, ValueError):
                pass


def backup_authorization(openssl):
    from production_preflight import release_inputs
    release_inputs(openssl)
    sys.path.insert(0, str(REPO / "backend"))
    from apps.common import production_authorization as auth
    auth.TRUST = PROD_TRUST
    auth.TICKET = SECRETS / "backup-approval"
    auth.INTERLOCK = SECRETS / "interlock"
    auth.OPENSSL = openssl
    recipient = (SECRETS / "backup-recipient").read_text().strip()
    if not re.fullmatch(r"age1[0-9a-z]{58}", recipient):
        raise ValueError("Invalid recovery recipient")

    def authorize():
        auth.authorize(
            "database",
            {**auth.DB, "user": auth.ROLES["backup"]},
            "backup",
            "backup",
            backup_constraints={
                "recipient": recipient,
                "media_volume": "ishchi-production_media",
                "destination": ROOT.as_posix(),
            },
        )

    authorize()
    return authorize, recipient


def capture_ledger():
    """Replay committed deletion audits, including missed runs, without exposing the MAC key to Django."""
    from erasure_ledger import append_erasure_event, load_and_verify_ledger
    path = PROD_LEDGER / "erasure-ledger.json"
    assert_no_reparse_point(path)
    require_private_acl(PROD_LEDGER)
    key = (SECRETS / "manifest_key").read_bytes()
    with exclusive_lock(PROD_LEDGER / "capture.lock"):
        doc = load_and_verify_ledger(path, key, deployment="ishchi-production")
        existing = {(event["user_id"], tuple(sorted(event["media_keys"]))) for event in doc["payload"]["events"]}
        rows = subprocess.check_output(COMPOSE + ["run", "--rm", "--no-deps", "-T", "backup", "erasures"],
                                       text=True, timeout=120)
        for line in rows.splitlines():
            event = json.loads(line)
            if event.pop("confirmed") is not True:
                raise ValueError("Deletion audit lacks a committed account tombstone")
            if (event["user_id"], tuple(sorted(event["media_keys"]))) in existing:
                continue
            event["erased_at"] = datetime.fromisoformat(event["erased_at"])
            doc = append_erasure_event(path, key, **event)
        return doc["payload"]["last_seq"], checksum(path)


def backup(age, openssl, *, ledger_path=None):
    if ledger_path and Path(ledger_path) != PROD_LEDGER / "erasure-ledger.json":
        raise ValueError("Expected deployment ledger")
    authorize, recipient = backup_authorization(openssl)
    require_private_acl(ROOT)
    with exclusive_lock(ROOT / "checkpoint.lock"):
        stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ") + "-" + uuid.uuid4().hex[:8]
        with writer_interlock(stamp) as lock_token:
            verify_quiesced_writers(check_db_sessions=True)
            folder = ROOT / stamp
            folder.mkdir(exist_ok=False)
            entries = {}
            for kind, ext in KINDS.items():
                authorize()
                verify_quiesced_writers(check_db_sessions=True)
                name = f"ishchi-{kind}-{stamp}.{ext}.age"
                output = folder / name
                partial = folder / (name + ".partial")
                command = COMPOSE + ["run", "--rm", "--no-deps", "-T", "backup", kind]
                with partial.open("xb") as out, subprocess.Popen(command, stdout=subprocess.PIPE) as producer:
                    try:
                        encrypt = subprocess.run([age, "-r", recipient], stdin=producer.stdout, stdout=out, timeout=1800)
                    except BaseException:
                        producer.kill()
                        raise
                    finally:
                        producer.stdout.close()
                    if producer.wait(timeout=60) or encrypt.returncode or partial.stat().st_size == 0:
                        raise RuntimeError("Incomplete encrypted checkpoint; unverified .partial retained")
                    out.flush()
                    os.fsync(out.fileno())
                partial.replace(output)
                entries[name] = checksum(output)

            # Re-verify quiesce state AND interlock continuity BEFORE publishing manifest.json.
            verify_quiesced_writers(check_db_sessions=True)
            current_lock = json.loads(INTERLOCK_FILE.read_bytes().decode("utf-8"))
            if current_lock.get("token") != lock_token:
                raise RuntimeError("Backup writer interlock modified mid-checkpoint; refusing manifest publication")

            payload = {"deployment": "ishchi-production", "checkpoint": stamp, "files": entries}
            authorize()
            payload["erasure_ledger_seq"], payload["erasure_ledger_sha256"] = capture_ledger()
            from checkpoint_parity import archived_media_hash, database_hashes
            reader = COMPOSE + ["run", "--rm", "--no-deps", "-T", "backup"]
            payload["integrity"] = database_hashes(reader + ["inventory"])
            payload["integrity"]["MEDIA"] = archived_media_hash(reader + ["media"])
            verify_quiesced_writers()
            authorize()

            partial_manifest = folder / "manifest.partial"
            with partial_manifest.open("xb") as file:
                file.write(json.dumps({"payload": payload, "mac": manifest_mac(payload)}).encode("utf-8"))
                file.flush()
                os.fsync(file.fileno())
            partial_manifest.replace(folder / "manifest.json")
            verify(stamp)
            print("Ciphertext and manifest verified", stamp)


def verify(stamp):
    if not re.fullmatch(r"[0-9]{8}T[0-9]{6}Z-[a-f0-9]{8}", stamp):
        raise ValueError("Invalid checkpoint name")
    folder = ROOT / stamp
    require_private_acl(folder)
    if any(folder.glob("*.partial")):
        raise ValueError("Unfinished .partial artifacts present in checkpoint directory")
    doc = json.loads((folder / "manifest.json").read_bytes())
    data = doc["payload"]
    names = {f"ishchi-{k}-{stamp}.{v}.age" for k, v in KINDS.items()}
    if (
        not hmac.compare_digest(manifest_mac(data), doc["mac"])
        or data["checkpoint"] != stamp
        or data["deployment"] != "ishchi-production"
        or set(data["files"]) != names
    ):
        raise ValueError("Invalid authenticated manifest")
    for name, digest in data["files"].items():
        if checksum(folder / name) != digest:
            raise ValueError("Ciphertext integrity failure")
    return folder


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="operation", required=True)
    create = commands.add_parser("backup")
    create.add_argument("--age", required=True)
    create.add_argument("--openssl", required=True)
    create.add_argument("--ledger")
    commands.add_parser("verify").add_argument("checkpoint")
    commands.add_parser("sync-ledger").add_argument("--openssl", required=True)
    restore = commands.add_parser("restore-plan")
    restore.add_argument("checkpoint")
    restore.add_argument("--offline-identity-path", required=True)
    args = parser.parse_args()
    if args.operation == "backup":
        backup(args.age, args.openssl, ledger_path=args.ledger)
    elif args.operation == "sync-ledger":
        backup_authorization(args.openssl)
        print("Authenticated erasure ledger sequence", capture_ledger()[0])
    else:
        folder = verify(args.checkpoint)
        if args.operation == "restore-plan":
            target = database_target("postgres-drill", 5432, "ishchi_marketplace_restore_drill", "ishchi_drill", restore=True)
            print(json.dumps(restore_plan(target, next(folder.glob("*.dump.age")), args.offline_identity_path), indent=2))
        else:
            print("PASS checkpoint integrity")
