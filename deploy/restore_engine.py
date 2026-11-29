"""Approved synthetic checkpoint only. Authenticate, restore once to an empty isolated target."""
from dataclasses import dataclass
import io
import json
import ntpath
from pathlib import Path, PurePosixPath
import subprocess
import tarfile

from ishchi_paths import assert_no_reparse_point
from local_backup import restrict_new_directory
from production_backup import SECRETS, verify
from production_preflight import release_inputs

@dataclass(frozen=True)
class RestoreTarget:
    compose: tuple
    service: str
    database: str
    role: str
    media: Path


BOOTSTRAP_USER = "postgres"
LIMIT = 128 * 1024 * 1024


def parse_restore_preflight(raw, *, expected_db, expected_user=BOOTSTRAP_USER):
    """Parse and strictly validate the five-column PostgreSQL pre-restore check."""
    lines = [line.strip() for line in str(raw).splitlines() if line.strip()]
    if len(lines) != 1:
        raise ValueError(f"Expected single-row pre-restore check result, got {len(lines)} lines")
    fields = lines[0].split("|")
    if len(fields) != 5:
        raise ValueError(f"Expected 5 pre-restore fields, got {len(fields)}: {fields!r}")
    database, session_user, local_peer_flag, empty_schema_flag, role_absent_flag = fields
    state = {
        "database": database,
        "session_user": session_user,
        "local_peer": local_peer_flag == "t",
        "empty_public_schema": empty_schema_flag == "t",
        "restore_role_absent": role_absent_flag == "t",
    }
    if database != expected_db:
        raise ValueError(f"Restore database mismatch: expected {expected_db!r}, got {database!r}")
    if session_user != expected_user:
        raise ValueError(f"Restore bootstrap session user mismatch: expected {expected_user!r}, got {session_user!r}")
    if local_peer_flag != "t":
        raise ValueError("Restore preflight requires a local peer PostgreSQL connection")
    if empty_schema_flag != "t":
        raise ValueError("Refusing restore: target public schema is not empty")
    if role_absent_flag != "t":
        raise ValueError("Refusing restore: restore role already exists")
    return state


def decrypt(age, identity, archive):
    path = Path(archive)
    if path.is_symlink() or path.is_junction() or not path.is_file():
        raise ValueError("Missing or unsafe encrypted archive")
    if path.stat().st_size > LIMIT:
        raise ValueError("Outside synthetic drill size budget")
    with subprocess.Popen([age, "-d", "-i", str(identity), str(path)], stdout=subprocess.PIPE) as child:
        data = child.stdout.read(LIMIT + 1)
        if len(data) > LIMIT:
            child.kill()
            raise ValueError("Oversized drill payload")
        if child.wait(timeout=30):
            raise ValueError("age authentication failed")
        return data


def validate_and_extract_media(media_bytes, destination, *, protect=restrict_new_directory):
    from local_backup import require_private_acl
    dest = Path(destination)
    assert_no_reparse_point(dest.parent)
    if not dest.parent.exists():
        dest.parent.mkdir(parents=False, exist_ok=False)
        protect(dest.parent)
    require_private_acl(dest.parent)
    assert_no_reparse_point(dest)
    if dest.exists() or dest.is_symlink() or dest.is_junction():
        raise ValueError("Refusing restore: destination media directory already exists or is a link")
    targets = set()
    expanded_total = 0
    with tarfile.open(fileobj=io.BytesIO(media_bytes), mode="r:") as archive:
        members = archive.getmembers()
        for member in members:
            path = PurePosixPath(member.name)
            if (not (member.isdir() or member.isfile()) or path.is_absolute() or ".." in path.parts
                    or any("\\" in s or ":" in s or "\x00" in s or ntpath.isreserved(s) for s in path.parts)
                    or path.as_posix().casefold() in targets):
                raise ValueError("Unsafe media inventory")
            if member.isfile():
                expanded_total += member.size
                if expanded_total > LIMIT:
                    raise ValueError("Oversized media expansion")
            targets.add(path.as_posix().casefold())
        dest.mkdir(exist_ok=False)
        protect(dest)
        extracted = []
        for member in members:
            target = dest.joinpath(*PurePosixPath(member.name).parts)
            if member.isdir():
                target.mkdir(exist_ok=True, parents=True)
            else:
                target.parent.mkdir(exist_ok=True, parents=True)
                payload = archive.extractfile(member).read()
                with target.open("xb") as out:
                    out.write(payload)
                extracted.append(PurePosixPath(member.name).as_posix())
        return extracted


def authenticated_ledger(checkpoint, folder, path, key_path, expected_sha256=None):
    from erasure_ledger import load_and_verify_ledger
    from local_backup import checksum

    if key_path is None or Path(key_path) != SECRETS / "manifest_key":
        raise ValueError("Expected this deployment's ledger authentication key")
    manifest = json.loads((folder / "manifest.json").read_bytes())["payload"]
    ledger = load_and_verify_ledger(
        Path(path), Path(key_path).read_bytes(),
        deployment=manifest["deployment"], checkpoint_id=checkpoint, expected_sha256=expected_sha256,
    )
    floor = manifest.get("erasure_ledger_seq")
    seq = ledger["payload"]["last_seq"]
    if floor is None or seq < floor or (seq == floor and checksum(Path(path)) != manifest["erasure_ledger_sha256"]):
        raise ValueError("Erasure ledger predates or conflicts with checkpoint")
    return ledger


def replay_ledger(ledger, target):
    """Use the isolated restore server's local peer, with all SQL in one transaction."""
    from erasure_ledger import reconcile_media_tree

    # Hex encoding keeps authenticated data separate from SQL and psql commands.
    events = json.dumps(ledger["payload"]["events"]).encode().hex()
    sql = f"""
BEGIN;
SET LOCAL ROLE {target.role};
DO $$ BEGIN
 IF current_database() <> '{target.database}' OR inet_client_addr() IS NOT NULL
 OR current_user <> '{target.role}' OR session_user <> 'postgres'
 THEN RAISE EXCEPTION 'unexpected restore target'; END IF;
END $$;
CREATE TEMP TABLE erased ON COMMIT DROP AS
SELECT * FROM jsonb_to_recordset(convert_from(decode('{events}','hex'),'UTF8')::jsonb)
 AS e(user_id uuid, phone_hmac text, erased_at timestamptz, media_keys jsonb);
UPDATE orders_service_order o SET status='CANCELLED',updated_at=e.erased_at
 FROM profiles_employer p JOIN erased e ON e.user_id=p.user_id
 WHERE o.employer_id=p.id AND o.status IN ('DRAFT','PUBLISHED','PAUSED');
UPDATE orders_service_order o SET status='CANCELLED',updated_at=e.erased_at
 FROM profiles_worker p JOIN erased e ON e.user_id=p.user_id
 WHERE o.direct_recipient_id=p.id AND o.status='DRAFT';
UPDATE invitations_order_invitation i SET status='CANCELLED',responded_at=e.erased_at,updated_at=e.erased_at
 FROM erased e WHERE i.status='PENDING' AND
 (i.worker_id IN (SELECT id FROM profiles_worker WHERE user_id=e.user_id)
 OR i.employer_id IN (SELECT id FROM profiles_employer WHERE user_id=e.user_id));
UPDATE applications_order_application a SET status='WITHDRAWN',responded_at=e.erased_at,updated_at=e.erased_at
 FROM profiles_worker p JOIN erased e ON e.user_id=p.user_id WHERE a.worker_id=p.id AND a.status='PENDING';
DELETE FROM categories_worker_category WHERE worker_id IN
 (SELECT id FROM profiles_worker JOIN erased USING(user_id));
DELETE FROM profiles_worker_portfolio WHERE worker_id IN
 (SELECT id FROM profiles_worker JOIN erased USING(user_id));
UPDATE profiles_worker p SET full_name='Deleted Worker '||left(e.user_id::text,8),
 bio='',phone_number='',photo='',location='',district='',skills='[]',experience_description='',
 is_available=false,verification_status='UNSUBMITTED',is_verified=false,verification_notes=''
 FROM erased e WHERE p.user_id=e.user_id;
UPDATE profiles_employer p SET full_name='Deleted Employer '||left(e.user_id::text,8),
 company_name='',bio='',phone_number='',email=NULL,photo='',location='',district='',address=''
 FROM erased e WHERE p.user_id=e.user_id;
DELETE FROM favorites_order WHERE user_id IN (SELECT user_id FROM erased);
DELETE FROM favorites_worker WHERE user_id IN (SELECT user_id FROM erased);
UPDATE accounts_user u SET phone_number=NULL,email=NULL,full_name='Deleted User '||left(u.id::text,8),
 password='!erased',is_active=false,is_phone_verified=false,account_status='DELETED',is_anonymized=true,
 anonymized_at=e.erased_at,token_version=u.token_version+1 FROM erased e
 WHERE u.id=e.user_id AND (NOT u.is_anonymized OR u.account_status <> 'DELETED');
INSERT INTO accounts_deletion_audit(id,user_id,phone_hash,erased_media_keys,role,reason,performed_by_id,created_at)
 SELECT gen_random_uuid(),u.id,e.phone_hmac,coalesce(e.media_keys,'[]'::jsonb),u.role,'',u.id,e.erased_at FROM accounts_user u
 JOIN erased e ON e.user_id=u.id WHERE NOT EXISTS (SELECT FROM accounts_deletion_audit WHERE user_id=u.id);
INSERT INTO token_blacklist_blacklistedtoken(blacklisted_at,token_id)
 SELECT e.erased_at,t.id FROM token_blacklist_outstandingtoken t JOIN erased e ON t.user_id=e.user_id
 ON CONFLICT (token_id) DO NOTHING;
SELECT DISTINCT k FROM erased CROSS JOIN LATERAL jsonb_array_elements_text(media_keys) AS m(k)
 WHERE NOT EXISTS (SELECT FROM profiles_worker WHERE photo=k)
 AND NOT EXISTS (SELECT FROM profiles_employer WHERE photo=k)
 AND NOT EXISTS (SELECT FROM profiles_worker_portfolio WHERE image=k);
COMMIT;
"""
    result = subprocess.run(list(target.compose) + ["--profile", "restore", "exec", "-T", "-u", BOOTSTRAP_USER,
        target.service, "psql", "-XAtq", "-v", "ON_ERROR_STOP=1", "-d", target.database],
        input=sql, text=True, check=True, stdout=subprocess.PIPE)
    return reconcile_media_tree(target.media, {"payload": {"events": [{"media_keys": result.stdout.splitlines()}]}})


def restore(target, checkpoint, age, identity, *, ledger_path=None, ledger_key_path=None, ledger_head=None, require_parity=False):
    release_inputs()
    folder = verify(checkpoint)
    ledger = authenticated_ledger(checkpoint, folder, ledger_path, ledger_key_path, ledger_head) if ledger_path is not None else None
    identity_path = Path(identity)
    if identity_path.is_symlink() or identity_path.is_junction() or not identity_path.is_file():
        raise ValueError("Missing or unsafe age recovery identity")
    media = decrypt(age, identity_path, folder / f"ishchi-media-{checkpoint}.tar.age")
    dump = decrypt(age, identity_path, folder / f"ishchi-database-{checkpoint}.dump.age")
    if target.media.exists() or target.media.is_symlink() or target.media.is_junction():
        raise ValueError("Refusing restore: target media directory already exists")
    exec_pg = list(target.compose) + ["exec", "-T", "-u", BOOTSTRAP_USER, target.service]
    raw_preflight = subprocess.check_output(
        exec_pg + ["psql", "-XAt", "-U", BOOTSTRAP_USER, "-d", target.database, "-c", "SELECT current_database(), session_user, inet_client_addr() IS NULL, "
                   "NOT EXISTS (SELECT FROM pg_class WHERE relnamespace='public'::regnamespace), "
                   f"NOT EXISTS (SELECT FROM pg_roles WHERE rolname='{target.role}');"],
        text=True,
    )
    parse_restore_preflight(raw_preflight, expected_db=target.database, expected_user=BOOTSTRAP_USER)
    validate_and_extract_media(media, target.media)
    subprocess.run(
        exec_pg + [
            "psql", "-X", "-v", "ON_ERROR_STOP=1", "-U", BOOTSTRAP_USER, "-d", target.database,
            "-c", f"CREATE ROLE {target.role} NOLOGIN; ALTER SCHEMA public OWNER TO {target.role};",
        ],
        check=True,
    )
    subprocess.run(
        exec_pg + [
            "pg_restore", "--single-transaction", "--exit-on-error", "--no-owner",
            "--no-privileges", f"--role={target.role}", "-U", BOOTSTRAP_USER, "-d", target.database,
        ],
        input=dump,
        check=True,
    )
    if require_parity:
        from checkpoint_parity import database_hashes, inventory_hash, media_inventory
        measured = database_hashes(exec_pg + ["psql", "-XAtq", "-v", "ON_ERROR_STOP=1", "-U", BOOTSTRAP_USER, "-d", target.database])
        measured["MEDIA"] = inventory_hash(media_inventory(target.media))
        if measured != json.loads((folder / "manifest.json").read_bytes())["payload"]["integrity"]:
            raise ValueError("Restored database or media differs from the checkpoint")
    if ledger is not None:
        replay_ledger(ledger, target)
    print("Restore completed. Compare source fingerprints and reconcile synthetic erasures before accepting.")


