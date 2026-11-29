import io
import json
from pathlib import Path
import sys
import tarfile
import uuid

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import production_secrets
import restore_engine as engine


def test_drill_bootstrap_in_production_secrets():
    assert "drill-bootstrap" in production_secrets.PASSWORDS


def test_validate_and_extract_media_enforces_parent_acl(tmp_path, monkeypatch):
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:") as tf:
        info = tarfile.TarInfo("orders/images/a.png")
        data = b"pngdata"
        info.size = len(data)
        tf.addfile(info, io.BytesIO(data))

    parent = tmp_path / "restricted_parent"
    dest = parent / "media"

    # Fail closed if parent ACL check raises
    def deny_acl(p):
        raise RuntimeError("RESTRICTED_OPERATOR_ACL_REQUIRED")

    import local_backup
    monkeypatch.setattr(local_backup, "require_private_acl", deny_acl)
    protected = []
    with pytest.raises(RuntimeError, match="RESTRICTED_OPERATOR_ACL_REQUIRED"):
        engine.validate_and_extract_media(buf.getvalue(), dest, protect=lambda p: protected.append(p))
    assert parent in protected

    # Succeeds when parent and dest pass ACL protection
    monkeypatch.setattr(local_backup, "require_private_acl", lambda p: None)
    extracted = engine.validate_and_extract_media(buf.getvalue(), tmp_path / "ok_parent" / "media", protect=lambda p: None)
    assert extracted == ["orders/images/a.png"]


def test_replay_ledger_preserves_erased_media_keys_and_is_transactional(tmp_path, monkeypatch):
    media_root = tmp_path / "media"
    (media_root / "workers" / "photos").mkdir(parents=True)
    photo = media_root / "workers" / "photos" / "u1.png"
    photo.write_bytes(b"img")

    uid = str(uuid.uuid4())
    ledger = {
        "payload": {
            "events": [
                {
                    "seq": 1,
                    "user_id": uid,
                    "phone_hmac": "a" * 64,
                    "media_keys": ["workers/photos/u1.png"],
                    "erased_at": "2026-11-28T05:00:00+00:00",
                }
            ]
        }
    }
    captured = {}

    class FakeRes:
        stdout = "workers/photos/u1.png\n"

    def fake_run(cmd, input=None, text=None, check=None, stdout=None):
        captured["sql"] = input
        return FakeRes()

    monkeypatch.setattr(engine.subprocess, "run", fake_run)
    target = engine.RestoreTarget(("docker",), "postgres-drill", "ishchi_marketplace_restore_drill", "ishchi_drill", media_root)
    res = engine.replay_ledger(ledger, target)
    sql = captured["sql"]
    assert "BEGIN;" in sql and "COMMIT;" in sql
    assert "INSERT INTO accounts_deletion_audit(id,user_id,phone_hash,erased_media_keys,role,reason,performed_by_id,created_at)" in sql
    assert "coalesce(e.media_keys,'[]'::jsonb)" in sql
    assert not photo.exists()
    assert res["removed_count"] == 1
