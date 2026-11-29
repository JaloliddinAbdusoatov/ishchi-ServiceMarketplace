"""Atomic signed ticket renewal, concurrency, anti-rollback, backup interlock, and accounts_user grant tests."""
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import time

from django.core.exceptions import ImproperlyConfigured
import pytest

from apps.accounts.models import User, UserRole
from apps.accounts.serializers import UserAccountUpdateSerializer
from apps.accounts.services.auth_service import AuthService
from apps.common import production_authorization as auth


@pytest.fixture
def signer(tmp_path, monkeypatch):
    binary = shutil.which("openssl") or str(Path("C:/Program Files/Git/usr/bin/openssl.exe"))
    auth.reset_generation_state()
    auth.verify_signature.cache_clear()
    monkeypatch.setattr(auth, "OPENSSL", binary)
    monkeypatch.setattr(auth, "TRUST", tmp_path / "trust")
    monkeypatch.setattr(auth, "TICKET", tmp_path / "approval")
    monkeypatch.setattr(auth, "INTERLOCK", tmp_path / "interlock")
    (tmp_path / "trust").mkdir()
    (tmp_path / "approval").mkdir()
    (tmp_path / "interlock").mkdir()
    for p in ("runtime", "migration", "backup"):
        (tmp_path / f"trust/min_generation.{p}").write_text("1", encoding="ascii")

    def run(*args, input_bytes=None):
        return subprocess.run(
            [binary, *args],
            cwd=tmp_path,
            input=input_bytes,
            check=True,
            capture_output=True,
        )

    run("genpkey", "-algorithm", "EC", "-pkeyopt", "ec_paramgen_curve:P-256", "-out", "fixture.key")
    run("pkey", "-in", "fixture.key", "-pubout", "-out", "trust/owner.pem")
    (tmp_path / "trust/release").write_text("unit-test-only", encoding="ascii")
    counter = {"gen": 0}

    def sign(generation=None, *, stage_only=False, crash_after_floor=False, **overrides):
        now = datetime.now(timezone.utc)
        payload = {
            "deployment": auth.DEPLOYMENT,
            "purpose": "runtime",
            "release": "unit-test-only",
            "not_before": (now - timedelta(minutes=10)).isoformat(),
            "expires_at": (now + timedelta(minutes=10)).isoformat(),
            "operations": ["database.connect", "redis.cache"],
            "targets": {
                "database": {**auth.DB, "user": auth.ROLES["runtime"]},
                "redis": auth.REDIS,
            },
            **overrides,
        }
        if generation is None:
            counter["gen"] += 1
            gen = counter["gen"]
        else:
            gen = generation
        envelope_bytes = auth.build_signed_envelope(
            payload,
            generation=gen,
            sign_fn=lambda msg: run("dgst", "-sha256", "-sign", "fixture.key", input_bytes=msg).stdout,
        )
        gens = tmp_path / "approval/generations"
        gens.mkdir(exist_ok=True)
        (gens / f"ticket-g{gen:08d}.json").write_bytes(envelope_bytes)
        if stage_only:
            (tmp_path / "approval/ticket.json.stage").write_bytes(envelope_bytes)
            return envelope_bytes
        purpose = payload["purpose"]
        floor_path = tmp_path / f"trust/min_generation.{purpose}"
        cur_floor = int(floor_path.read_text(encoding="ascii").strip()) if floor_path.is_file() else 0
        # Floor-first durable commit point before ticket activation.
        if gen > cur_floor:
            fstage = tmp_path / f"trust/min_generation.{purpose}.stage.{gen}"
            fstage.write_text(str(gen), encoding="ascii")
            for attempt in range(20):
                try:
                    fstage.replace(floor_path)
                    break
                except PermissionError:
                    if os.name != "nt" or attempt == 19:
                        raise
                    time.sleep(0.002)
        if crash_after_floor:
            (tmp_path / "approval/ticket.json.stage").write_bytes(envelope_bytes)
            return envelope_bytes
        stage = tmp_path / f"approval/ticket.json.tmp.{gen}"
        stage.write_bytes(envelope_bytes)
        target_ticket = tmp_path / "approval/ticket.json"
        for attempt in range(20):
            try:
                stage.replace(target_ticket)
                break
            except PermissionError:
                if os.name != "nt" or attempt == 19:
                    raise
                time.sleep(0.002)
        return envelope_bytes

    yield sign
    auth.reset_generation_state()
    auth.verify_signature.cache_clear()


def test_signed_runtime_grant_and_revocation(signer, tmp_path):
    signer()
    db = {**auth.DB, "user": auth.ROLES["runtime"]}
    auth.authorize("database", db, "connect", "runtime")
    auth.authorize("redis", auth.REDIS, "cache", "runtime")
    for key, wrong in (("host", "postgres-work"), ("user", auth.ROLES["migration"]), ("dbname", "ishchi_test")):
        with pytest.raises(ImproperlyConfigured):
            auth.authorize("database", {**db, key: wrong}, "connect", "runtime")
    for resource, target, operation in (("database", db, "migrate"), ("redis", auth.REDIS, "lock")):
        with pytest.raises(ImproperlyConfigured):
            auth.authorize(resource, target, operation, "runtime")
    (tmp_path / "approval/ticket.json").unlink()
    with pytest.raises(ImproperlyConfigured):
        auth.authorize("database", db, "connect", "runtime")


@pytest.mark.parametrize(
    "override",
    [
        {"deployment": "ishchi-local"},
        {"purpose": "migration"},
        {"release": "other-release"},
        {"expires_at": "2001-01-01T00:00:00Z"},
        {"not_before": "2099-01-01T00:00:00Z"},
        {"targets": {}},
        {"operations": ["database.migrate"]},
    ],
)
def test_signed_wrong_scope_fails(signer, override):
    signer(**override)
    with pytest.raises(ImproperlyConfigured):
        auth.authorize("redis", auth.REDIS, "cache", "runtime")


def test_modified_envelope_or_legacy_two_file_fails(signer, tmp_path):
    signer()
    ticket_path = tmp_path / "approval/ticket.json"
    doc = json.loads(ticket_path.read_text(encoding="utf-8"))
    doc["payload"] = doc["payload"].replace("unit-test-only", "tampered")
    ticket_path.write_text(json.dumps(doc), encoding="utf-8")
    with pytest.raises(ImproperlyConfigured):
        auth.authorize("redis", auth.REDIS, "cache", "runtime")

    ticket_path.unlink()
    (tmp_path / "approval/approval.json").write_text("{}", encoding="utf-8")
    (tmp_path / "approval/approval.sig").write_bytes(b"0" * 64)
    with pytest.raises(ImproperlyConfigured):
        auth.authorize("redis", auth.REDIS, "cache", "runtime")


def test_atomic_concurrent_renewal_and_anti_rollback_and_interruption(signer, tmp_path):
    old_bytes = signer(generation=1)
    db = {**auth.DB, "user": auth.ROLES["runtime"]}
    auth.authorize("database", db, "connect", "runtime")

    # Staged interrupted file must not disturb active ticket.json.
    signer(generation=2, stage_only=True, release="wrong-if-activated")
    auth.authorize("database", db, "connect", "runtime")

    transient_denials = []
    unexpected_errors = []

    def reader():
        deadline = time.monotonic() + 0.5
        while time.monotonic() < deadline:
            try:
                auth.authorize("database", db, "connect", "runtime")
            except ImproperlyConfigured as exc:
                # Floor-first renewal may briefly fail closed between floor commit and ticket activation.
                transient_denials.append(exc)
            except Exception as exc:
                unexpected_errors.append(exc)
                return

    with ThreadPoolExecutor(max_workers=4) as pool:
        futures = [pool.submit(reader) for _ in range(3)]
        for gen in range(2, 8):
            signer(generation=gen)
            time.sleep(0.03)
        for fut in futures:
            fut.result()
    assert not unexpected_errors, f"Unexpected non-fail-closed errors: {unexpected_errors}"
    auth.authorize("database", db, "connect", "runtime")

    # Rollback to valid older generation envelope must fail closed.
    (tmp_path / "approval/ticket.json").write_bytes(old_bytes)
    with pytest.raises(ImproperlyConfigured):
        auth.authorize("database", db, "connect", "runtime")

    # Separate OS process (simulating second Gunicorn worker / container restart) rejects replayed generation N.
    import sys
    probe_code = (
        "import sys; sys.path.insert(0, sys.argv[1]); "
        "from pathlib import Path; from django.core.exceptions import ImproperlyConfigured; "
        "from apps.common import production_authorization as a; "
        "a.OPENSSL = sys.argv[2]; a.TRUST = Path(sys.argv[3]); a.TICKET = Path(sys.argv[4]); a.INTERLOCK = Path(sys.argv[5]); "
        "db = {**a.DB, 'user': a.ROLES['runtime']}\n"
        "try:\n a.authorize('database', db, 'connect', 'runtime')\nexcept ImproperlyConfigured:\n sys.exit(0)\n"
        "raise AssertionError('Replayed generation accepted in fresh worker process')"
    )
    res = subprocess.run(
        [sys.executable, "-B", "-c", probe_code, str(Path(__file__).resolve().parents[1]),
         str(auth.OPENSSL), str(tmp_path / "trust"), str(tmp_path / "approval"), str(tmp_path / "interlock")],
        capture_output=True, text=True, check=False,
    )
    assert res.returncode == 0, res.stderr

    # Tampering envelope generation without re-signing fails closed.
    signer(generation=8)
    doc = json.loads((tmp_path / "approval/ticket.json").read_text(encoding="utf-8"))
    doc["generation"] = 99
    (tmp_path / "approval/ticket.json").write_text(json.dumps(doc), encoding="utf-8")
    with pytest.raises(ImproperlyConfigured):
        auth.authorize("database", db, "connect", "runtime")

    # Missing, empty, or malformed min_generation floor fails closed.
    signer(generation=9)
    floor_file = tmp_path / "trust/min_generation.runtime"
    for bad in ("", "not-an-int", "0", "-3"):
        floor_file.write_text(bad, encoding="ascii")
        with pytest.raises(ImproperlyConfigured):
            auth.authorize("database", db, "connect", "runtime")
    floor_file.unlink()
    with pytest.raises(ImproperlyConfigured):
        auth.authorize("database", db, "connect", "runtime")
    floor_file.write_text("9", encoding="ascii")

    # Purpose isolation: runtime at generation 9 does NOT invalidate migration generation 1.
    mig_db = {**auth.DB, "user": auth.ROLES["migration"]}
    signer(generation=1, purpose="migration", targets={"database": mig_db}, operations=["database.connect", "database.migrate"])
    auth.authorize("database", mig_db, "migrate", "migration")

    # Floor-first crash recovery: crash after advancing floor to 10 (before activating ticket 10)
    # fails closed on old ticket 9 in both current and fresh OS processes, then recovers on ticket 10.
    signer(generation=10, crash_after_floor=True)
    with pytest.raises(ImproperlyConfigured):
        auth.authorize("database", db, "connect", "runtime")
    res2 = subprocess.run(
        [sys.executable, "-B", "-c", probe_code, str(Path(__file__).resolve().parents[1]),
         str(auth.OPENSSL), str(tmp_path / "trust"), str(tmp_path / "approval"), str(tmp_path / "interlock")],
        capture_output=True, text=True, check=False,
    )
    assert res2.returncode == 0, res2.stderr
    signer(generation=10)
    auth.authorize("database", db, "connect", "runtime")


def test_writer_interlock_blocks_runtime_and_migration_but_not_backup(signer, tmp_path):
    signer(generation=1)
    db = {**auth.DB, "user": auth.ROLES["runtime"]}
    auth.authorize("database", db, "connect", "runtime")

    lock_file = tmp_path / "interlock/backup.lock"
    lock_file.write_text('{"operation":"database.backup"}', encoding="ascii")
    with pytest.raises(ImproperlyConfigured):
        auth.authorize("database", db, "connect", "runtime")
    with pytest.raises(ImproperlyConfigured):
        auth.authorize("redis", auth.REDIS, "cache", "runtime")

    bkp_db = {**auth.DB, "user": auth.ROLES["backup"]}
    bkp_constraints = {"recipient": "age1" + "a" * 58, "media_volume": "v", "destination": "D:/b"}
    signer(
        generation=2,
        purpose="backup",
        operations=["database.backup"],
        targets={"database": bkp_db},
        backup=bkp_constraints,
    )
    auth.authorize("database", bkp_db, "backup", "backup", backup_constraints=bkp_constraints)

    lock_file.unlink()
    signer(generation=3)
    auth.authorize("database", db, "connect", "runtime")


def test_schema_requires_separately_signed_operator(signer):
    target = {**auth.DB, "user": auth.ROLES["migration"]}
    signer(purpose="migration", targets={"database": target}, operations=["database.connect", "database.migrate"])
    auth.authorize("database", target, "migrate", "migration")
    with pytest.raises(ImproperlyConfigured):
        auth.authorize("database", target, "migrate", "runtime")


@pytest.mark.django_db
def test_accounts_user_orm_paths_do_not_require_privileged_update_columns(django_assert_num_queries):
    user, _ = AuthService.register_user(
        phone_number="+998901234567",
        password="StrongPass2026!@#",
        full_name="Ordinary Worker",
        role=UserRole.WORKER,
        email="worker@example.com",
    )
    ser = UserAccountUpdateSerializer(instance=user, data={"full_name": "Updated Name"}, partial=True)
    assert ser.is_valid(), ser.errors
    with django_assert_num_queries(1) as captured:
        ser.save()
    sql = captured[0]["sql"].lower()
    for privileged_col in ('"is_staff"', '"is_superuser"', '"role"'):
        assert privileged_col not in sql, f"Unexpected privileged column updated by Me serializer: {sql}"

    AuthService.anonymize_and_delete_account(
        user=user,
        password="StrongPass2026!@#",
        performed_by=user,
        require_password=True,
    )
    user.refresh_from_db()
    assert user.is_anonymized is True and user.role == UserRole.WORKER


def test_production_grants_and_verify_sql_protect_accounts_user_privileged_columns():
    root = Path(__file__).resolve().parents[2]
    grants_sql = (root / "deploy/production/grants.sql").read_text(encoding="utf-8")
    verify_sql = (root / "deploy/production/verify.sql").read_text(encoding="utf-8")
    assert "GRANT SELECT, INSERT, UPDATE ON TABLE public.accounts_user" not in grants_sql
    assert re.search(r"GRANT UPDATE\s*\([^)]*full_name[^)]*\)\s*ON TABLE public\.accounts_user TO ishchi_prod_app", grants_sql)
    grant_block = grants_sql.split("GRANT UPDATE (", 1)[1].split(") ON TABLE public.accounts_user", 1)[0]
    for protected in ("is_staff", "is_superuser", "role", "id", "created_at"):
        assert not re.search(rf"\b{protected}\b", grant_block), f"{protected} leaked into runtime UPDATE grant"
    assert "ishchi_accounts_user_privilege_guard" in grants_sql
    for col in ("is_staff", "is_superuser", "role", "id"):
        assert f"has_column_privilege(runtime,'public.accounts_user','{col}','UPDATE')" in verify_sql
    assert "ishchi_accounts_user_privilege_guard" in verify_sql
