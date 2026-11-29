"""Independent, HMAC-authenticated non-PII erasure ledger and idempotent restore reconciliation."""
from datetime import datetime, timezone
import hashlib
import hmac
import json
import os
from pathlib import Path, PurePosixPath
import re
import uuid

ALLOWED_MEDIA_PREFIXES = ("workers/photos/", "workers/portfolio/", "employers/photos/")
UUID_RE = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}\Z")


def canonical_json(obj):
    return json.dumps(obj, sort_keys=True, separators=(",", ":")).encode("utf-8")


def _compute_mac(key_bytes, payload):
    if len(key_bytes) < 32:
        raise ValueError("Ledger MAC key must be at least 32 bytes")
    return hmac.new(key_bytes, canonical_json(payload), hashlib.sha256).hexdigest()


def validate_erased_media_key(key):
    if not isinstance(key, str) or not key.startswith(ALLOWED_MEDIA_PREFIXES):
        raise ValueError(f"Invalid erasure media key prefix: {key!r}")
    if any(ch in key for ch in ("\\", ":", "\x00", "\r", "\n")):
        raise ValueError(f"Unsafe characters in erasure media key: {key!r}")
    parts = key.split("/")
    if any(part in ("", ".", "..") for part in parts):
        raise ValueError(f"Traversal segment in erasure media key: {key!r}")
    return PurePosixPath(key).as_posix()


def create_empty_ledger(path, key_bytes, *, deployment="ishchi-production"):
    target = Path(path)
    if target.exists() or target.is_symlink() or target.is_junction():
        raise ValueError("Refusing to overwrite existing erasure ledger")
    payload = {
        "version": 1,
        "deployment": deployment,
        "last_seq": 0,
        "updated_at": datetime.now(timezone.utc).isoformat(),
        "events": [],
    }
    doc = {"payload": payload, "mac": _compute_mac(key_bytes, payload)}
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp = target.with_suffix(target.suffix + f".tmp.{uuid.uuid4().hex[:8]}")
    tmp.write_bytes(canonical_json(doc))
    tmp.replace(target)
    return doc


def append_erasure_event(
    path,
    key_bytes,
    *,
    user_id,
    phone_hmac,
    media_keys=(),
    checkpoint_id=None,
    erased_at=None,
):
    """Append a non-PII erasure tombstone with monotonic sequence number and atomic rename."""
    uid = str(uuid.UUID(str(user_id)))
    if not re.fullmatch(r"[0-9a-f]{64}", str(phone_hmac)):
        raise ValueError("phone_hmac must be a 64-hex keyed digest")
    normalized_media = sorted({validate_erased_media_key(k) for k in media_keys})
    doc = load_and_verify_ledger(path, key_bytes)
    payload = doc["payload"]
    for existing in payload["events"]:
        if existing["user_id"] == uid and set(existing.get("media_keys", [])) == set(normalized_media):
            return doc  # Idempotent record for same user + media set.
    next_seq = int(payload["last_seq"]) + 1
    ts = (erased_at or datetime.now(timezone.utc)).astimezone(timezone.utc).isoformat()
    payload["events"].append({
        "seq": next_seq,
        "user_id": uid,
        "phone_hmac": str(phone_hmac),
        "media_keys": normalized_media,
        "checkpoint_id": checkpoint_id,
        "erased_at": ts,
    })
    payload["last_seq"] = next_seq
    payload["updated_at"] = ts
    updated = {"payload": payload, "mac": _compute_mac(key_bytes, payload)}
    target = Path(path)
    tmp = target.with_suffix(target.suffix + f".tmp.{uuid.uuid4().hex[:8]}")
    with tmp.open("xb") as out:
        out.write(canonical_json(updated))
        out.flush()
        os.fsync(out.fileno())
    tmp.replace(target)
    return updated


def load_and_verify_ledger(path, key_bytes, *, deployment=None, checkpoint_id=None, expected_sha256=None):
    """Load, authenticate, and structurally validate the independent erasure ledger."""
    target = Path(path)
    if target.is_symlink() or target.is_junction() or not target.is_file():
        raise ValueError("Missing or unsafe erasure ledger file")
    raw = target.read_bytes()
    if expected_sha256 is not None and not hmac.compare_digest(hashlib.sha256(raw).hexdigest(), expected_sha256):
        raise ValueError("Ledger differs from independently retained head")
    doc = json.loads(raw.decode("utf-8"))
    payload = doc.get("payload")
    mac = doc.get("mac", "")
    if not isinstance(payload, dict) or not hmac.compare_digest(_compute_mac(key_bytes, payload), mac):
        raise ValueError("Erasure ledger HMAC authentication failed")
    if payload.get("version") != 1:
        raise ValueError("Unsupported erasure ledger version")
    if deployment and payload.get("deployment") != deployment:
        raise ValueError("Erasure ledger deployment mismatch")
    events = payload.get("events")
    if not isinstance(events, list):
        raise ValueError("Malformed erasure ledger events list")
    expected_seq = 0
    for event in events:
        expected_seq += 1
        if event.get("seq") != expected_seq:
            raise ValueError("Non-monotonic erasure ledger sequence")
        if not UUID_RE.fullmatch(str(event.get("user_id", ""))):
            raise ValueError("Invalid user_id in erasure ledger")
        for key in event.get("media_keys", []):
            validate_erased_media_key(key)
    if payload.get("last_seq") != expected_seq:
        raise ValueError("Erasure ledger last_seq mismatch")
    if checkpoint_id is not None and not re.fullmatch(r"[0-9]{8}T[0-9]{6}Z-[a-f0-9]{8}", str(checkpoint_id)):
        raise ValueError("Invalid checkpoint_id")
    return doc


def reconcile_media_tree(media_root, ledger_doc):
    """Remove any restored media files corresponding to erased media tombstones (idempotent, symlink-safe)."""
    root = Path(media_root).resolve()
    if not root.is_dir():
        raise ValueError("Missing restored media root")
    removed = []
    for event in ledger_doc["payload"]["events"]:
        for key in event.get("media_keys", []):
            norm = validate_erased_media_key(key)
            candidate = (root / PurePosixPath(norm))
            if candidate.is_symlink() or candidate.is_junction():
                raise ValueError(f"Symlink or junction refused during erasure reconciliation: {norm}")
            resolved = candidate.resolve(strict=False)
            if root not in resolved.parents:
                raise ValueError(f"Path escape refused during erasure reconciliation: {norm}")
            if resolved.is_file():
                resolved.unlink()
                removed.append(norm)
    return {"removed_count": len(removed), "events_checked": len(ledger_doc["payload"]["events"])}


def reconcile_restored_accounts(cursor, ledger_doc):
    """Idempotently re-anonymize any user rows present in a restored DB snapshot that appear in the erasure ledger."""
    scrubbed_users = 0
    audits_inserted = 0
    for event in ledger_doc["payload"]["events"]:
        uid = event["user_id"]
        short_id = uid[:8]
        cursor.execute("SELECT is_anonymized, account_status, token_version, role FROM accounts_user WHERE id = %s", (uid,))
        row = cursor.fetchone()
        if row is not None:
            is_anon, acct_status, token_ver, user_role = row
            if not is_anon or acct_status != "DELETED":
                cursor.execute(
                    "UPDATE accounts_user SET phone_number = NULL, email = NULL, full_name = %s, "
                    "password = %s, is_active = FALSE, is_phone_verified = FALSE, account_status = 'DELETED', "
                    "is_anonymized = TRUE, anonymized_at = %s, token_version = %s WHERE id = %s",
                    (f"Deleted User {short_id}", "!erased-during-restore-reconciliation", event["erased_at"], int(token_ver) + 1, uid),
                )
                scrubbed_users += 1
            cursor.execute("SELECT 1 FROM accounts_deletion_audit WHERE user_id = %s", (uid,))
            if cursor.fetchone() is None:
                cursor.execute(
                    "INSERT INTO accounts_deletion_audit (id, user_id, phone_hash, role, reason, performed_by_id, created_at) "
                    "VALUES (%s, %s, %s, %s, '', %s, %s)",
                    (str(uuid.uuid4()), uid, event["phone_hmac"], user_role or "WORKER", uid, event["erased_at"]),
                )
                audits_inserted += 1
    return {
        "events_processed": len(ledger_doc["payload"]["events"]),
        "users_scrubbed": scrubbed_users,
        "audits_inserted": audits_inserted,
    }
