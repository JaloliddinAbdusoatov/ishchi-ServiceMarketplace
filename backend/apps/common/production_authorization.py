"""Owner-signed atomic deployment grants and fail-closed writer interlocks."""
import base64
from datetime import datetime, timedelta, timezone
from functools import lru_cache
import hashlib
import json
import logging
import os
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
import threading
import time

from django.core.exceptions import ImproperlyConfigured

TRUST = Path("/run/ishchi-trust")
TICKET = Path("/run/ishchi-approval")
INTERLOCK = Path("/run/ishchi-interlock")
OPENSSL = "/usr/bin/openssl"
DEPLOYMENT = "ishchi-production/emotionflow.uz"
DB = {"host": "postgres-production", "port": "5432", "dbname": "ishchi_marketplace_production"}
REDIS = {"host": "redis-production", "port": 6379, "database": 0, "user": "ishchi_prod_cache"}
ROLES = {"runtime": "ishchi_prod_app", "migration": "ishchi_prod_migrator", "backup": "ishchi_prod_backup"}
MAX_ENVELOPE_BYTES = 65536

_GENERATION_LOCK = threading.Lock()
_HIGH_WATER_GENERATIONS: dict[tuple[str, str, str, str], int] = {}


def reset_generation_state():
    """Clear in-process anti-rollback watermarks (for isolated tests only)."""
    with _GENERATION_LOCK:
        _HIGH_WATER_GENERATIONS.clear()


@lru_cache(maxsize=16)
def verify_signature(key, signature, message):
    # Verify exactly the signed canonical bytes parsed by the caller.
    with TemporaryDirectory() as directory:
        pub = Path(directory) / "public.pem"
        sig = Path(directory) / "signature"
        pub.write_bytes(key)
        sig.write_bytes(signature)
        result = subprocess.run(
            [OPENSSL, "dgst", "-sha256", "-verify", str(pub), "-signature", str(sig)],
            input=message,
            capture_output=True,
            timeout=3,
        )
    return result.returncode == 0


def _interlock_active(purpose):
    if purpose == "backup":
        return False
    for candidate in (INTERLOCK / "backup.lock", TICKET / "maintenance.lock"):
        if candidate.exists() or candidate.is_symlink():
            return True
    return False


def build_signed_envelope(payload_dict, *, generation, sign_fn):
    """Build a single atomic versioned signed ticket envelope with generation bound into the signed payload."""
    if not isinstance(generation, int) or isinstance(generation, bool) or not (1 <= generation <= 10**12):
        raise ValueError("Ticket generation must be a positive integer within bounds")
    signed_payload = {**payload_dict, "generation": generation}
    payload_text = json.dumps(signed_payload, sort_keys=True, separators=(",", ":"))
    payload_bytes = payload_text.encode("utf-8")
    signature = sign_fn(payload_bytes)
    envelope = {
        "version": 2,
        "generation": generation,
        "payload": payload_text,
        "payload_sha256": hashlib.sha256(payload_bytes).hexdigest(),
        "signature_b64": base64.b64encode(signature).decode("ascii"),
    }
    return json.dumps(envelope, sort_keys=True, separators=(",", ":")).encode("utf-8")


def _load_atomic_grant(owner_key_bytes):
    ticket_path = TICKET / "ticket.json"
    for attempt in range(5):
        try:
            if ticket_path.is_symlink() or ticket_path.is_junction() or not ticket_path.is_file():
                raise ValueError("Missing or unsafe atomic ticket envelope")
            raw = ticket_path.read_bytes()
            break
        except PermissionError:
            if os.name != "nt" or attempt == 4:
                raise
            time.sleep(0.005)
    if len(raw) > MAX_ENVELOPE_BYTES:
        raise ValueError("Oversized ticket envelope")
    envelope = json.loads(raw.decode("utf-8"))
    if not isinstance(envelope, dict) or envelope.get("version") != 2:
        raise ValueError("Unsupported ticket envelope version")
    generation = envelope.get("generation")
    if not isinstance(generation, int) or isinstance(generation, bool) or not (1 <= generation <= 10**12):
        raise ValueError("Invalid ticket generation")
    payload_text = envelope.get("payload")
    sig_b64 = envelope.get("signature_b64")
    if not isinstance(payload_text, str) or not isinstance(sig_b64, str):
        raise ValueError("Malformed ticket envelope fields")
    payload_bytes = payload_text.encode("utf-8")
    if envelope.get("payload_sha256") != hashlib.sha256(payload_bytes).hexdigest():
        raise ValueError("Ticket payload digest mismatch")
    signature = base64.b64decode(sig_b64.encode("ascii"), validate=True)
    if not verify_signature(owner_key_bytes, signature, payload_bytes):
        raise ValueError("Invalid ticket signature")
    grant = json.loads(payload_text)
    if not isinstance(grant, dict) or grant.get("generation") != generation:
        raise ValueError("Invalid or mismatched signed grant generation")
    return generation, grant


def _read_min_generation_floor(purpose):
    """Read mandatory owner-managed purpose-specific generation floor from :ro trust mount (fail closed)."""
    if purpose not in ("runtime", "migration", "backup"):
        raise ValueError("Unknown authorization purpose")
    floor_path = TRUST / f"min_generation.{purpose}"
    for attempt in range(5):
        try:
            if floor_path.is_symlink() or floor_path.is_junction() or not floor_path.is_file():
                raise ValueError("Missing or unsafe min_generation trust floor")
            text = floor_path.read_text(encoding="ascii").strip()
            break
        except PermissionError:
            if os.name != "nt" or attempt == 4:
                raise
            time.sleep(0.005)
    if not text or not text.isdigit():
        raise ValueError("Malformed min_generation trust floor")
    floor = int(text)
    if not (1 <= floor <= 10**12):
        raise ValueError("Out-of-range min_generation trust floor")
    return floor


def authorize(resource, target, operation, purpose, *, backup_constraints=None):
    try:
        if _interlock_active(purpose):
            raise ValueError("Backup writer interlock active")
        expected = {**DB, "user": ROLES[purpose]} if resource == "database" else REDIS
        scopes = {
            "runtime": {"database.connect", "redis.cache", "redis.lock"},
            "migration": {"database.connect", "database.migrate"},
            "backup": {"database.backup"},
        }
        scope = resource + "." + operation
        if target != expected or scope not in scopes[purpose]:
            raise ValueError()

        owner_key_bytes = (TRUST / "owner.pem").read_bytes()
        release_text = (TRUST / "release").read_text(encoding="utf-8").strip()
        min_floor = _read_min_generation_floor(purpose)
        generation, grant = _load_atomic_grant(owner_key_bytes)

        start, end = (datetime.fromisoformat(grant[field].replace("Z", "+00:00")) for field in ("not_before", "expires_at"))
        if start.utcoffset() is None or end.utcoffset() is None:
            raise ValueError("Ticket validity window must be timezone-aware UTC")
        if purpose == "backup" and (not backup_constraints or grant.get("backup") != backup_constraints):
            raise ValueError()
        now = datetime.now(timezone.utc)
        if not (
            start <= now < end <= start + timedelta(days=7)
            and grant["deployment"] == DEPLOYMENT
            and grant["purpose"] == purpose
            and grant["release"] == release_text
            and grant["release"]
            and grant["targets"][resource] == expected
            and isinstance(grant["operations"], list)
            and scope in grant["operations"]
            and (purpose != "migration" or "database.migrate" in grant["operations"])
        ):
            raise ValueError()

        watermark_key = (DEPLOYMENT, purpose, str(TRUST), str(TICKET))
        with _GENERATION_LOCK:
            seen_gen = max(_HIGH_WATER_GENERATIONS.get(watermark_key, 0), min_floor)
            if generation < seen_gen:
                raise ValueError("Ticket generation rollback rejected")
            _HIGH_WATER_GENERATIONS[watermark_key] = generation
    except (KeyError, ValueError, OSError, TypeError, subprocess.SubprocessError):
        logging.getLogger(__name__).warning("Production authorization denied")
        label = "Redis" if resource == "redis" else "database"
        raise ImproperlyConfigured(
            f"Production {label} access is blocked: local attestations cannot grant owner authority."
        ) from None
