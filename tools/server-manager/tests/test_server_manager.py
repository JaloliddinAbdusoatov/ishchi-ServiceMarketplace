import os
from pathlib import Path
import sys

import pytest
from PySide6.QtWidgets import QApplication

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from ishchi_manager.assets import ensure_app_icons
from ishchi_manager.collector import Snapshot
from ishchi_manager.config import load_config
from ishchi_manager.redaction import redact_text
from ishchi_manager.runner import LogStreamer
from ishchi_manager.ui.main_window import MainWindow


@pytest.fixture(scope="module")
def qapp():
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    app = QApplication.instance() or QApplication([])
    yield app


def test_config_and_allowlist():
    cfg = load_config()
    assert cfg.domain == "emotionflow.uz"
    assert cfg.script_path("start-server.ps1").is_file()
    with pytest.raises(ValueError):
        cfg.script_path("evil.ps1")


def test_redaction():
    raw = "Authorization: Bearer abc123.def password=mysecret token=xyz host=0123456789abcdef0123456789abcdef0123456789abcdef.invalid user=+998901234567 a@b.uz"
    clean = redact_text(raw)
    assert "abc123" not in clean
    assert "mysecret" not in clean
    assert "xyz" not in clean
    assert ".invalid" not in clean
    assert "+998901234567" not in clean
    assert "a@b.uz" not in clean


def test_log_streamer_rejects_unapproved_service():
    cfg = load_config()
    ls = LogStreamer(cfg)
    with pytest.raises(ValueError):
        ls.start_stream("ishchi-test")


def test_icons_and_mainwindow(qapp, tmp_path):
    png, ico = ensure_app_icons(tmp_path)
    assert png.is_file() and ico.is_file()

    cfg = load_config()
    win = MainWindow(cfg)
    win.timer.stop()
    assert win.minimumWidth() == 1000 and win.minimumHeight() == 650

    snap = Snapshot(
        intended_state="ONLINE", actual_state="ONLINE", last_error="",
        docker_running=True, https_ready=True, host_cpu_pct=12.5,
        host_ram_pct=45.0, host_ram_used_gb=7.2, host_ram_total_gb=16.0,
        disk_free_gb=120.0, disk_total_gb=500.0,
        containers=[{"service": s, "name": s, "status": "running", "health": "healthy", "started_at": "2026-11-28", "restarts": "0", "image": "img", "cpu": "0.1%", "mem": "50MiB"} for s in ("gateway", "backend", "postgres-production", "redis-production")],
        checkpoints=[{"name": "20261128T052828Z-4ecfcf47", "size_mb": 0.05, "manifest_ok": True}],
        latest_checkpoint="20261128T052828Z-4ecfcf47", backup_age_hours=0.5,
        usb_available=True, usb_reason="Verified", usb_serial="4439311306749493326", usb_fs="FAT32", usb_free_gb=14.63,
        owner_keys_available=True, ledger_seq=1, ledger_updated="2026-11-28 05:05:09",
        auth_tickets={"runtime": {"gen": 2, "expires": "2026-12-05", "valid": True}, "backup": {"gen": 2, "expires": "2026-12-05", "valid": True}, "migration": {"gen": 2, "expires": "2026-11-28", "valid": True}},
        tls_certs={"tls.crt": "Feb 26 2027 GMT", "postgres.crt": "Feb 26 2027 GMT", "redis.crt": "Feb 26 2027 GMT"},
        telegram_configured=False, cloudflared_status="Running", alerts=[], collected_utc="2026-11-28 15:00:00 UTC",
    )
    win._apply_snapshot(snap)
    assert "ONLINE" in win.p_dash.v_intended.text()
    assert win.p_cont.table.rowCount() == 4
    assert win.p_back.table.rowCount() == 1
    win._exit_manager()
