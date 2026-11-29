"""Offline regression tests for C.2 hardening: restore, mounts, role lifecycle, fingerprints, PKI, interlock, erasure."""
import hashlib
import io
import json
from pathlib import Path
import sqlite3
import tarfile
import uuid

import pytest

DEPLOY_DIR = Path(__file__).resolve().parent
REHEARSAL_DIR = DEPLOY_DIR / "rehearsal"
REPO_ROOT = DEPLOY_DIR.parent
import sys
for _p in (str(DEPLOY_DIR), str(REHEARSAL_DIR)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import check_config  # noqa: E402
import erasure_ledger  # noqa: E402
import fingerprints  # noqa: E402
import ishchi_paths  # noqa: E402
import mounts  # noqa: E402
import production_backup  # noqa: E402
import production_secrets  # noqa: E402
import restore_drill  # noqa: E402


# --- 1. Automated restore validation ---

def test_restore_preflight_parses_five_fields_and_rejects_defects():
    valid = f"{restore_drill.RESTORE}|postgres|t|t|t\n"
    parsed = restore_drill.parse_restore_preflight(valid)
    assert parsed == {
        "database": restore_drill.RESTORE,
        "session_user": "postgres",
        "local_peer": True,
        "empty_public_schema": True,
        "restore_role_absent": True,
    }
    bad_inputs = [
        f"{restore_drill.RESTORE}|postgres|t|t",  # old 4-field bug
        "wrong_db|postgres|t|t|t",
        f"{restore_drill.RESTORE}|ishchi_rh2_app|t|t|t",
        f"{restore_drill.RESTORE}|postgres|f|t|t",
        f"{restore_drill.RESTORE}|postgres|t|f|t",
        f"{restore_drill.RESTORE}|postgres|t|t|f",
        "",
        f"{valid}{valid}",
    ]
    for bad in bad_inputs:
        with pytest.raises(ValueError):
            restore_drill.parse_restore_preflight(bad)


def test_restore_media_extractor_rejects_traversal_and_duplicates(tmp_path, monkeypatch):
    monkeypatch.setattr(restore_drill, "restrict_new_directory", lambda p: None)
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:") as tar:
        info = tarfile.TarInfo("../escape.txt")
        data = b"bad"
        info.size = len(data)
        tar.addfile(info, io.BytesIO(data))
    with pytest.raises(ValueError):
        restore_drill.validate_and_extract_media(buf.getvalue(), tmp_path / "rst1")

    buf2 = io.BytesIO()
    with tarfile.open(fileobj=buf2, mode="w:") as tar:
        for nm in ("media/a.txt", "media/A.txt"):
            info = tarfile.TarInfo(nm)
            info.size = 1
            tar.addfile(info, io.BytesIO(b"x"))
    with pytest.raises(ValueError):
        restore_drill.validate_and_extract_media(buf2.getvalue(), tmp_path / "rst2")


# --- 2. Windows secret mount verification ---

def test_mounts_normalization_mountinfo_and_negative_fixtures(monkeypatch):
    assert mounts.normalize_secret_target("db-password") == "/run/secrets/db-password"
    assert mounts.normalize_secret_target("/run/secrets/django") == "/run/secrets/django"
    for bad in ("../etc/passwd", "/etc/passwd", "/run/secrets/sub/key", "/run/secrets/", "a\\b", ""):
        with pytest.raises(ValueError):
            mounts.normalize_secret_target(bad)

    import yaml
    compose = yaml.safe_load((REHEARSAL_DIR / "compose.rehearsal.yml").read_text(encoding="utf-8"))
    # Rehearsal secrets live in D:/ISHCHI/rehearsal-v3/secrets/, not production root.
    monkeypatch.setattr(mounts, "ALLOWED_SECRETS_PREFIX", ishchi_paths.REHEARSAL_V3_SECRETS.as_posix() + "/")
    for svc_name, svc in compose["services"].items():
        paths = mounts.validate_service_definition(svc_name, svc, compose["secrets"])
        assert len(paths) == len(set(paths)) >= 2
        net_none = str(svc.get("network_mode", "")).startswith("service:")
        cmd = mounts.build_probe_command(["docker", "compose"], svc_name, paths, override_file="net.yml" if net_none else None)
        assert "--entrypoint" in cmd and "--no-deps" in cmd and "--service-ports" not in cmd
        if net_none:
            assert "-f" in cmd and "net.yml" in cmd

    # Reject duplicate target, unauthorized source dir, and authority key mounts.
    bad_svc = {
        "user": "10001:10001", "read_only": True, "cap_drop": ["ALL"],
        "secrets": ["django", {"source": "postgres_ca", "target": "/run/secrets/django"}],
    }
    with pytest.raises(ValueError):
        mounts.validate_service_definition("bad", bad_svc, compose["secrets"])
    with pytest.raises(ValueError):
        mounts.validate_secret_source("evil", {"file": "D:/ISHCHI/rehearsal-v3/authority/signer.key"})

    # Simulate both Debian glibc and Alpine BusyBox NTFS read-only mountinfo lines.
    mountinfo_ok = (
        "101 50 0:42 /django /run/secrets/django ro,noatime master:1 - 9p D: rw\n"
        "102 50 0:42 /db-password /run/secrets/db-password ro,noatime master:1 - virtiofs D: rw\n"
    )
    assert mounts.verify_mountinfo_read_only(mountinfo_ok, ["/run/secrets/django", "db-password"])

    mountinfo_rw = "101 50 0:42 /django /run/secrets/django rw,relatime - ext4 /dev/sda1 rw\n"
    with pytest.raises(ValueError):
        mounts.verify_mountinfo_read_only(mountinfo_rw, ["/run/secrets/django"])
    with pytest.raises(ValueError):
        mounts.verify_mountinfo_read_only("broken line without separator", ["/run/secrets/django"])


# --- 3. Database role lifecycle validation SQL ---

def test_role_lifecycle_sql_files_separate_stages_cleanly():
    prod_dir = DEPLOY_DIR / "production"
    pre = (prod_dir / "roles_pre_migration.sql").read_text(encoding="utf-8")
    win = (prod_dir / "roles_migration_window.sql").read_text(encoding="utf-8")
    post_prod = (prod_dir / "roles.sql").read_text(encoding="utf-8")
    post_rh = (REHEARSAL_DIR / "roles.sql").read_text(encoding="utf-8")
    assert "Pre-migration target public schema must be empty" in pre
    assert "Active migration-window role attributes mismatch" in win
    assert "must be NOLOGIN" in post_prod and "Active migrator sessions" in post_prod
    assert "must be NOLOGIN" in post_rh and "ishchi_rh3_migrator" in post_rh
    assert "accounts" in post_prod and "0002_accounts_user_privilege_guard" in post_prod


# --- 4. Fingerprint comparison & narrow canonicalization ---

def test_fingerprint_canonicalizes_only_ast_equivalent_array_casts_and_catches_real_diffs():
    src_def = "CHECK (((status)::text = ANY ((ARRAY['ASSIGNED'::character varying, 'IN_PROGRESS'::character varying, 'COMPLETED'::character varying, 'CANCELLED'::character varying])::text[])))"
    rst_def = "CHECK (((status)::text = ANY (ARRAY[('ASSIGNED'::character varying)::text, ('IN_PROGRESS'::character varying)::text, ('COMPLETED'::character varying)::text, ('CANCELLED'::character varying)::text])))"
    assert fingerprints.canonicalize_constraint_definition(src_def) == fingerprints.canonicalize_constraint_definition(rst_def)

    modified_def = "CHECK (((status)::text = ANY (ARRAY[('ASSIGNED'::character varying)::text, ('PAUSED'::character varying)::text])))"
    assert fingerprints.canonicalize_constraint_definition(src_def) != fingerprints.canonicalize_constraint_definition(modified_def)

    base = {
        "TABLE": ["orders_service_order_assigned_workers"],
        "DATA": ["orders_service_order_assigned_workers|0|"],
        "COL": ["orders_service_order_assigned_workers|status|character varying(20)|true|'ASSIGNED'::character varying"],
        "CON": [f"orders_service_order_assigned_workers|assignment_valid_status|c|true|false|false|{src_def}"],
        "IDX": ["orders_service_order_assigned_workers|idx|CREATE INDEX ..."],
        "TRG": ["orders_service_order_assigned_workers|t|O|false|false|CREATE TRIGGER ..."],
        "FN": ["ishchi_check_hiring|p_order uuid|false|search_path=pg_catalog, public, pg_temp|abc"],
        "SEQ": ["orders_service_order_assigned_workers_id_seq|1|false"],
    }
    rst_equiv = {**base, "CON": [f"orders_service_order_assigned_workers|assignment_valid_status|c|true|false|false|{rst_def}"]}
    res = fingerprints.compare_snapshots(base, rst_equiv)
    assert res["matched"] is True and "CON" in res["raw_differences"] and not res["canonical_differences"]

    rst_diff_seq = {**rst_equiv, "SEQ": ["orders_service_order_assigned_workers_id_seq|1|true"]}
    assert fingerprints.compare_snapshots(base, rst_diff_seq)["matched"] is False


# --- 5. Ingress topology check_config negative regressions ---

def test_check_config_enforces_ingress_and_isolated_data_networks(tmp_path):
    for rel in (
        "deploy/compose.production.yml", "deploy/nginx.conf.example", "deploy/redis/redis.conf.example",
        "deploy/redis/users.acl.example", "backend/Dockerfile", "frontend/Dockerfile",
        "backend/.dockerignore", "frontend/.dockerignore", "backend/config/gunicorn.py",
    ):
        dest = tmp_path / rel
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_text((REPO_ROOT / rel).read_text(encoding="utf-8"), encoding="utf-8")
    check_config.check(tmp_path)

    # Putting postgres on ingress must fail config checks.
    bad_compose = (tmp_path / "deploy/compose.production.yml").read_text(encoding="utf-8").replace(
        "  postgres-production:\n", "  postgres-production:\n    networks: [ingress, default]\n"
    )
    (tmp_path / "deploy/compose.production.yml").write_text(bad_compose, encoding="utf-8")
    with pytest.raises(AssertionError):
        check_config.check(tmp_path)


# --- 6. Backup interlock & Erasure ledger reconciliation ---

def test_backup_interlock_and_erasure_ledger_reconciliation(tmp_path, monkeypatch):
    lock_path = tmp_path / "interlock/backup.lock"
    with production_backup.writer_interlock("20261127T120000Z-12345678", lock_path=lock_path):
        assert lock_path.is_file()
        with pytest.raises(ValueError):
            with production_backup.writer_interlock("20261127T120001Z-12345678", lock_path=lock_path):
                pass
    assert not lock_path.exists()

    # Erasure ledger HMAC + media + SQLite account reconciliation + idempotency.
    key = b"k" * 64
    ledger_path = tmp_path / "erasure-ledger.json"
    erasure_ledger.create_empty_ledger(ledger_path, key)
    uid = str(uuid.uuid4())
    ph_hash = hashlib.sha256(b"+998901112233").hexdigest()
    erasure_ledger.append_erasure_event(
        ledger_path, key, user_id=uid, phone_hmac=ph_hash,
        media_keys=["workers/photos/erased.jpg"], checkpoint_id="20261127T095641Z-3aa5a277",
    )
    media_root = tmp_path / "restored-media"
    (media_root / "workers/photos").mkdir(parents=True)
    (media_root / "workers/photos/erased.jpg").write_bytes(b"pii")
    (media_root / "workers/photos/keep.jpg").write_bytes(b"ok")

    doc = erasure_ledger.load_and_verify_ledger(ledger_path, key, checkpoint_id="20261127T095641Z-3aa5a277")
    res1 = erasure_ledger.reconcile_media_tree(media_root, doc)
    assert res1["removed_count"] == 1
    assert not (media_root / "workers/photos/erased.jpg").exists()
    assert (media_root / "workers/photos/keep.jpg").exists()
    res2 = erasure_ledger.reconcile_media_tree(media_root, doc)
    assert res2["removed_count"] == 0

    # Tampered ledger rejected cleanly.
    raw = json.loads(ledger_path.read_text(encoding="utf-8"))
    raw["payload"]["last_seq"] = 99
    ledger_path.write_text(json.dumps(raw), encoding="utf-8")
    with pytest.raises(ValueError):
        erasure_ledger.load_and_verify_ledger(ledger_path, key)


def test_centralized_paths_enforce_canonical_boundaries_and_reject_escapes():
    assert ishchi_paths.PROD_SECRETS == Path("D:/ISHCHI/production/secrets")
    assert ishchi_paths.REHEARSAL_V3_SECRETS == Path("D:/ISHCHI/rehearsal-v3/secrets")
    assert not (ishchi_paths.PROD_ROOT / "authority").as_posix() in (
        ishchi_paths.PROD_SECRETS.as_posix(),
        ishchi_paths.PROD_TRUST.as_posix(),
        ishchi_paths.PROD_BACKUPS.as_posix(),
    )
    ishchi_paths.validate_exact_directory("D:/ISHCHI/production/secrets", ishchi_paths.PROD_SECRETS)
    ishchi_paths.ensure_under_root("D:/ISHCHI/rehearsal-v3/config-abcdef123456", ishchi_paths.REHEARSAL_V3_ROOT)
    for bad in (
        "D:/ISHCHI/production/secrets/../authority",
        "D:\\ISHCHI\\production\\secrets",
        "\\\\server\\share\\secrets",
        "relative/path",
        "D:/Ishchi-production-secrets",
    ):
        with pytest.raises(ValueError):
            ishchi_paths.validate_exact_directory(bad, ishchi_paths.PROD_SECRETS, require_forward_slashes=True)
    with pytest.raises(ValueError):
        ishchi_paths.ensure_under_root("D:/ISHCHI/rehearsal-v2/secrets", ishchi_paths.REHEARSAL_V3_ROOT)


def test_backup_interlock_exclusive_threads_processes_and_crash_recovery(tmp_path):
    import subprocess
    import sys
    import threading
    import time

    # 1. Multi-thread concurrency across 5 rounds with 6 contending threads per round: exactly 1 winner per round.
    lock_path = tmp_path / "interlock/backup.lock"
    for round_idx in range(5):
        barrier = threading.Barrier(6)
        winners = []
        failures = []
        guard = threading.Lock()

        def contend(tid):
            barrier.wait()
            try:
                with production_backup.writer_interlock(f"20261127T12000{round_idx}Z-12345678", lock_path=lock_path) as tok:
                    with guard:
                        winners.append((tid, tok))
                    time.sleep(0.03)
            except ValueError as exc:
                with guard:
                    failures.append(str(exc))

        threads = [threading.Thread(target=contend, args=(i,)) for i in range(6)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        assert len(winners) == 1 and len(failures) == 5
        assert not lock_path.exists()

    # 2. Multi-process OS-level concurrency: 4 independent Python processes race on Windows NTFS O_CREAT|O_EXCL.
    proc_lock = tmp_path / "interlock/proc_backup.lock"
    worker_code = (
        "import sys, time; sys.path.insert(0, sys.argv[1]); import production_backup; "
        "from pathlib import Path\n"
        "try:\n"
        "  with production_backup.writer_interlock('20261127T120000Z-aaaaaaaa', lock_path=Path(sys.argv[2])):\n"
        "    time.sleep(0.25)\n"
        "    print('WIN')\n"
        "except ValueError:\n"
        "  print('DENIED')\n"
    )
    procs = [
        subprocess.Popen([sys.executable, "-B", "-c", worker_code, str(DEPLOY_DIR), str(proc_lock)],
                         stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        for _ in range(4)
    ]
    outs = [p.communicate(timeout=15)[0].strip() for p in procs]
    assert outs.count("WIN") == 1 and outs.count("DENIED") == 3
    assert not proc_lock.exists()

    # 3. Partial/malformed lock blocks new acquisition; token mismatch does not unlink; crash leaves fail-closed lock.
    bad_lock = tmp_path / "interlock/bad.lock"
    bad_lock.parent.mkdir(parents=True, exist_ok=True)
    bad_lock.write_text("{partial", encoding="ascii")
    with pytest.raises(ValueError):
        with production_backup.writer_interlock("20261127T120000Z-bbbbbbbb", lock_path=bad_lock):
            pass
    assert bad_lock.is_file()

    # Token mismatch during active lock does not unlink another owner's lock.
    own_lock = tmp_path / "interlock/own.lock"
    with production_backup.writer_interlock("20261127T120000Z-cccccccc", lock_path=own_lock):
        own_lock.write_text('{"token":"other-owner"}', encoding="ascii")
    assert own_lock.is_file()


def test_rendered_v3_bundle_path_isolation_and_offline_init_contract(tmp_path, monkeypatch):
    import shutil
    import subprocess
    import sys

    sys.path.insert(0, str(REHEARSAL_DIR))
    import fixtures
    import rehearse

    # Canonical source must remain production.
    assert ishchi_paths.PROD_ROOT == Path("D:/ISHCHI/production")
    assert production_secrets.ROOT == Path("D:/ISHCHI/production/secrets")

    # Build isolated temporary bundle and verify _verify_rendered_modules passes and catches old defect.
    bundle = tmp_path / "v3-bundle"
    rehearse.build(bundle)
    rendered_paths = bundle / "deploy/ishchi_paths.py"
    rendered_paths.write_text(
        rendered_paths.read_text(encoding="utf-8").replace('INFRA_ROOT / "rehearsal-v3"', 'INFRA_ROOT / "production"'),
        encoding="utf-8",
    )
    with pytest.raises(subprocess.CalledProcessError):
        rehearse._verify_rendered_modules(bundle)

    # Exercise fixtures.setup() root-consistency & initialization contract in isolated tmp_path.
    (tmp_path / "iso").mkdir()
    iso_secrets = tmp_path / "iso/secrets"
    iso_trust = tmp_path / "iso/trust"
    iso_auth = tmp_path / "iso/authority"
    monkeypatch.setattr(fixtures, "ROOT", iso_secrets)
    monkeypatch.setattr(fixtures, "TRUST", iso_trust)
    monkeypatch.setattr(fixtures, "AUTH", iso_auth)
    monkeypatch.setattr(production_secrets, "ROOT", iso_secrets)
    monkeypatch.setattr(production_secrets, "TRUST", iso_trust)
    monkeypatch.setattr(fixtures, "restrict_new_directory", lambda p: None)
    monkeypatch.setattr(fixtures, "require_private_acl", lambda p: None)
    monkeypatch.setattr(production_secrets, "restrict_new_directory", lambda p: None)
    monkeypatch.setattr(production_secrets, "require_private_acl", lambda p: None)

    ssl_bin = production_secrets.resolve_openssl()
    age_keygen = "D:/ISHCHI/tools/age-v1.3.2/age-keygen.exe"
    assert Path(age_keygen).is_file()
    fixtures.setup(ssl_bin, age_keygen)
    assert (iso_secrets / "interlock").is_dir()
    assert (iso_trust / "owner.pem").is_file()
    for p in ("runtime", "migration", "backup"):
        assert (iso_trust / f"min_generation.{p}").read_text(encoding="ascii").strip() == "1"
    assert len(fixtures.verify_pki_chains(ssl_bin, iso_secrets)) == 6
