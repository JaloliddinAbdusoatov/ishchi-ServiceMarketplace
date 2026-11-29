from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import subprocess
import sys

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import production_publisher as publisher
from production_secrets import resolve_openssl


def test_detached_publication_and_restart_floor(tmp_path, monkeypatch):
    ssl = resolve_openssl()
    trust, secrets = tmp_path / "trust", tmp_path / "secrets"
    trust.mkdir()
    secrets.mkdir()
    monkeypatch.setattr(publisher, "require_private_acl", lambda path: None)
    private = tmp_path / "disposable-test.key"
    subprocess.run([ssl, "genpkey", "-algorithm", "EC", "-pkeyopt", "ec_paramgen_curve:P-256",
                    "-out", private], check=True, capture_output=True)
    subprocess.run([ssl, "pkey", "-in", private, "-pubout", "-out", trust / "owner.pem"], check=True, capture_output=True)
    refs = "|".join("example.invalid/" + name + "@sha256:" + ch * 64 for name, ch in (("backend", "a"), ("frontend", "b")))
    (trust / "release").write_text(refs)
    (secrets / "backup-recipient").write_text("age1" + "a" * 58)
    now = datetime.now(timezone.utc) - timedelta(seconds=1)
    for purpose in publisher.SCOPES:
        floor = trust / ("min_generation." + purpose)
        floor.write_text("1")
        dest = secrets / (purpose + "-approval")
        dest.mkdir()
        doc = publisher.payload(purpose, now, now + timedelta(minutes=10), secrets, trust)
        raw = publisher.canonical(doc)
        sign = lambda data: subprocess.run([ssl, "dgst", "-sha256", "-sign", private], input=data,
                                           check=True, capture_output=True).stdout
        with pytest.raises(subprocess.CalledProcessError):
            publisher.publish(raw, sign(b"different"), ssl, secrets, trust)
        assert floor.read_text() == "1" and not (dest / "ticket.json").exists()
        publisher.publish(raw, sign(raw), ssl, secrets, trust)
        assert floor.read_text() == "2" and json.loads((dest / "ticket.json").read_bytes())["generation"] == 2
        with pytest.raises(ValueError):
            publisher.publish(raw, sign(raw), ssl, secrets, trust)
        raw = publisher.canonical(publisher.payload(purpose, now, now + timedelta(minutes=20), secrets, trust))
        publisher.publish(raw, sign(raw), ssl, secrets, trust)
        assert floor.read_text() == "3"
        bad = json.loads(raw)
        bad.update(generation=4, release="unapproved")
        with pytest.raises(ValueError):
            publisher.publish(publisher.canonical(bad), sign(publisher.canonical(bad)), ssl, secrets, trust)
    with pytest.raises(ValueError):
        publisher.payload("migration", now, now + timedelta(hours=1), secrets, trust)
