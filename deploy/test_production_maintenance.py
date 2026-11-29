import io
import json
from pathlib import Path
import sys

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import production_maintenance as maint


class _FakeResp:
    def __init__(self, body: bytes):
        self._buf = io.BytesIO(body)

    def read(self):
        return self._buf.read()

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False


def test_telegram_alert_requires_secrets_and_sends_sanitized(tmp_path, monkeypatch):
    monkeypatch.setattr(maint, "require_private_acl", lambda p: None)
    with pytest.raises(FileNotFoundError):
        maint.send_telegram_alert("test", secrets_dir=tmp_path)

    (tmp_path / "telegram_bot_token").write_text("123456:ABCDEF_valid_token_string_here", encoding="ascii")
    (tmp_path / "telegram_chat_id").write_text("-1001234567890", encoding="ascii")

    captured = {}

    def fake_open(req, timeout=10):
        captured["url"] = req.full_url
        captured["data"] = req.data.decode("utf-8")
        return _FakeResp(json.dumps({"ok": True}).encode("utf-8"))

    assert maint.send_telegram_alert("Disk warning", secrets_dir=tmp_path, opener=fake_open) is True
    assert captured["url"].endswith("/sendMessage")
    assert "chat_id=-1001234567890" in captured["data"]
    assert "Disk+warning" in captured["data"]


def test_sync_erasure_ledger_mirrors_off_device(tmp_path, monkeypatch):
    ledger_dir = tmp_path / "ledger"
    ledger_dir.mkdir()
    ledger_file = ledger_dir / "erasure-ledger.json"
    ledger_file.write_text('{"payload":{"last_seq":3}}', encoding="utf-8")
    off_device = tmp_path / "external_ssd"
    off_device.mkdir()

    monkeypatch.setattr(maint, "PROD_LEDGER", ledger_dir)
    monkeypatch.setattr(maint, "backup_authorization", lambda ssl: (lambda: None, "age1" + "a" * 58))
    monkeypatch.setattr(maint, "capture_ledger", lambda: (3, "abc123"))

    res = maint.sync_erasure_ledger("openssl", off_device_dir=off_device)
    assert res["seq"] == 3
    assert res["sha256"] == "abc123"
    assert (off_device / "erasure-ledger.json").read_text(encoding="utf-8") == '{"payload":{"last_seq":3}}'
