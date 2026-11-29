"""All seven dashboard pages for ISHCHI Server Manager."""
from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QApplication,
    QComboBox,
    QGridLayout,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QPlainTextEdit,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from ..collector import Snapshot
from ..config import APPROVED_SERVICES, ManagerConfig
from .widgets import make_card, make_metric_card, set_status_color


class DashboardPage(QWidget):
    action_requested = Signal(str)

    def __init__(self, cfg: ManagerConfig, parent=None):
        super().__init__(parent)
        root = QVBoxLayout(self)
        root.setSpacing(12)

        hdr = QHBoxLayout()
        title = QLabel("Production Dashboard")
        title.setObjectName("PageTitle")
        hdr.addWidget(title)
        hdr.addStretch()
        self.updated_lbl = QLabel("Last refresh: -")
        hdr.addWidget(self.updated_lbl)
        root.addLayout(hdr)

        # Action bar
        bar = QHBoxLayout()
        self.btn_start = QPushButton("Start Server")
        self.btn_start.setObjectName("SuccessBtn")
        self.btn_stop = QPushButton("Stop Server")
        self.btn_stop.setObjectName("DangerBtn")
        self.btn_restart = QPushButton("Restart Server")
        self.btn_restart.setObjectName("PrimaryBtn")
        self.btn_backup = QPushButton("Create Backup")
        self.btn_backup.setObjectName("PrimaryBtn")
        self.btn_refresh = QPushButton("Refresh Status")
        self.btn_refresh.setObjectName("SecondaryBtn")
        for btn, act in (
            (self.btn_start, "start"),
            (self.btn_stop, "stop"),
            (self.btn_restart, "restart"),
            (self.btn_backup, "backup"),
            (self.btn_refresh, "refresh"),
        ):
            btn.clicked.connect(lambda _=False, a=act: self.action_requested.emit(a))
            bar.addWidget(btn)
        bar.addStretch()
        root.addLayout(bar)

        # Metrics grid
        grid = QGridLayout()
        grid.setSpacing(10)
        self.c_state, self.v_intended, self.s_actual = make_metric_card("Server State", "-")
        self.c_https, self.v_https, self.s_domain = make_metric_card("Private HTTPS Origin", "-")
        self.c_host, self.v_host, self.s_disk = make_metric_card("Host CPU / RAM", "-")
        self.c_docker, self.v_docker, self.s_docker = make_metric_card("Containers", "-")
        self.c_backup, self.v_backup, self.s_usb = make_metric_card("Latest Backup & USB", "-")
        self.c_sec, self.v_auth, self.s_tls = make_metric_card("Auth & TLS Expiry", "-")
        self.c_cf, self.v_cf, self.s_tg = make_metric_card("Cloudflared & Telegram", "-")
        self.c_ledger, self.v_ledger, self.s_ledger = make_metric_card("Erasure Ledger", "-")

        cards = [
            (self.c_state, 0, 0), (self.c_https, 0, 1), (self.c_host, 0, 2), (self.c_docker, 0, 3),
            (self.c_backup, 1, 0), (self.c_sec, 1, 1), (self.c_cf, 1, 2), (self.c_ledger, 1, 3),
        ]
        for card, r, c in cards:
            grid.addWidget(card, r, c)
        root.addLayout(grid)

        # Live operation console
        op_card, op_lay = make_card("Operation Output & Progress")
        self.op_log = QPlainTextEdit()
        self.op_log.setReadOnly(True)
        self.op_log.setMaximumBlockCount(1000)
        op_lay.addWidget(self.op_log)
        root.addWidget(op_card, 1)

        self.s_domain.setText(f"{cfg.domain} ({cfg.origin_host}:{cfg.origin_port})")

    def set_busy(self, busy: bool) -> None:
        for b in (self.btn_start, self.btn_stop, self.btn_restart, self.btn_backup):
            b.setEnabled(not busy)

    def update_snapshot(self, s: Snapshot) -> None:
        self.updated_lbl.setText(f"Updated: {s.collected_utc}")
        self.v_intended.setText(f"Intended: {s.intended_state}")
        set_status_color(self.v_intended, s.intended_state)
        self.s_actual.setText(f"Actual: {s.actual_state}" + (f" | {s.last_error[:60]}" if s.last_error else ""))

        self.v_https.setText("READY (200)" if s.https_ready else "OFFLINE / UNREACHABLE")
        set_status_color(self.v_https, "PASS" if s.https_ready else "OFFLINE")

        self.v_host.setText(f"CPU {s.host_cpu_pct}% | RAM {s.host_ram_pct}%")
        self.s_disk.setText(f"{s.host_ram_used_gb}/{s.host_ram_total_gb} GiB | Disk Free {s.disk_free_gb} GiB")

        healthy = sum(1 for c in s.containers if c["status"] == "running" and c["health"] in ("healthy", "none"))
        self.v_docker.setText(f"{healthy}/4 Healthy" if s.docker_running else "Docker Stopped")
        set_status_color(self.v_docker, "ONLINE" if healthy == 4 else ("OFFLINE" if not s.docker_running else "DEGRADED"))
        self.s_docker.setText("Engine: RUNNING" if s.docker_running else "Engine: STOPPED")

        age_txt = f"{s.backup_age_hours}h ago" if s.backup_age_hours is not None else "never"
        self.v_backup.setText(s.latest_checkpoint)
        self.s_usb.setText(f"Age: {age_txt} | USB: {'Verified ' + str(s.usb_free_gb) + ' GiB' if s.usb_available else s.usb_reason}")

        rt = s.auth_tickets.get("runtime", {})
        bk = s.auth_tickets.get("backup", {})
        self.v_auth.setText("VALID" if (rt.get("valid") and bk.get("valid")) else "EXPIRED / INVALID")
        set_status_color(self.v_auth, "VALID" if (rt.get("valid") and bk.get("valid")) else "EXPIRED")
        self.s_tls.setText(f"RT exp: {rt.get('expires', '-')[:10]} | TLS: {s.tls_certs.get('tls.crt', '-')[:11]}")

        self.v_cf.setText(f"Connector: {s.cloudflared_status}")
        set_status_color(self.v_cf, s.cloudflared_status)
        self.s_tg.setText(f"Telegram: {'CONFIGURED' if s.telegram_configured else 'NOT CONFIGURED'}")

        self.v_ledger.setText(f"Seq: {s.ledger_seq}" if s.ledger_seq is not None else "Missing")
        self.s_ledger.setText(f"Updated: {s.ledger_updated}")


class ContainersPage(QWidget):
    view_logs_requested = Signal(str)

    def __init__(self, parent=None):
        super().__init__(parent)
        root = QVBoxLayout(self)
        title = QLabel("Production Containers")
        title.setObjectName("PageTitle")
        root.addWidget(title)

        self.table = QTableWidget(len(APPROVED_SERVICES), 7)
        self.table.setHorizontalHeaderLabels(["Service", "Status", "Health", "CPU", "Memory", "Restarts", "Image"])
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        self.table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        root.addWidget(self.table, 1)

        bar = QHBoxLayout()
        btn_logs = QPushButton("View Selected Service Logs")
        btn_logs.setObjectName("PrimaryBtn")
        btn_logs.clicked.connect(self._emit_selected)
        bar.addWidget(btn_logs)
        bar.addStretch()
        root.addLayout(bar)

    def _emit_selected(self) -> None:
        row = self.table.currentRow()
        if row >= 0:
            item = self.table.item(row, 0)
            if item:
                self.view_logs_requested.emit(item.text())

    def update_snapshot(self, s: Snapshot) -> None:
        for row, c in enumerate(s.containers):
            vals = [c["service"], c["status"], c["health"], c["cpu"], c["mem"], c["restarts"], c["image"]]
            for col, v in enumerate(vals):
                self.table.setItem(row, col, QTableWidgetItem(str(v)))


class BackupsPage(QWidget):
    backup_action = Signal(str, str)

    def __init__(self, parent=None):
        super().__init__(parent)
        root = QVBoxLayout(self)
        title = QLabel("Encrypted Backups & USB Recovery")
        title.setObjectName("PageTitle")
        root.addWidget(title)

        info_row = QHBoxLayout()
        self.c_usb, self.v_usb, self.s_usb = make_metric_card("USB Backup Destination", "-")
        self.c_ldg, self.v_ldg, self.s_ldg = make_metric_card("Erasure Ledger", "-")
        info_row.addWidget(self.c_usb)
        info_row.addWidget(self.c_ldg)
        root.addLayout(info_row)

        bar = QHBoxLayout()
        for text, act, obj in (
            ("Create Encrypted Backup", "backup", "PrimaryBtn"),
            ("Verify Selected Checkpoint", "verify", "SecondaryBtn"),
            ("Sync Erasure Ledger", "sync_ledger", "SecondaryBtn"),
            ("Open Backup Folder", "open_dir", "SecondaryBtn"),
        ):
            b = QPushButton(text)
            b.setObjectName(obj)
            b.clicked.connect(lambda _=False, a=act: self._emit_action(a))
            bar.addWidget(b)
        bar.addStretch()
        root.addLayout(bar)

        self.table = QTableWidget(0, 3)
        self.table.setHorizontalHeaderLabels(["Checkpoint ID", "Size (MiB)", "Manifest Integrity"])
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        self.table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        root.addWidget(self.table, 1)

        note = QLabel("Note: Live one-click restore into production is intentionally disabled. Use isolated restore tooling (production_restore.py).")
        root.addWidget(note)

    def _emit_action(self, act: str) -> None:
        ckpt = ""
        row = self.table.currentRow()
        if row >= 0 and self.table.item(row, 0):
            ckpt = self.table.item(row, 0).text()
        elif self.table.rowCount() > 0:
            ckpt = self.table.item(self.table.rowCount() - 1, 0).text()
        self.backup_action.emit(act, ckpt)

    def update_snapshot(self, s: Snapshot) -> None:
        self.v_usb.setText("VERIFIED" if s.usb_available else "UNAVAILABLE")
        set_status_color(self.v_usb, "VERIFIED" if s.usb_available else "UNAVAILABLE")
        self.s_usb.setText(f"Serial: {s.usb_serial} | FS: {s.usb_fs} | Free: {s.usb_free_gb} GiB" if s.usb_available else s.usb_reason)

        self.v_ldg.setText(f"Sequence {s.ledger_seq}" if s.ledger_seq is not None else "Missing")
        self.s_ldg.setText(f"Updated: {s.ledger_updated}")

        self.table.setRowCount(len(s.checkpoints))
        for row, ck in enumerate(s.checkpoints):
            self.table.setItem(row, 0, QTableWidgetItem(ck["name"]))
            self.table.setItem(row, 1, QTableWidgetItem(str(ck["size_mb"])))
            self.table.setItem(row, 2, QTableWidgetItem("OK (manifest present)" if ck["manifest_ok"] else "INCOMPLETE"))


class MonitoringPage(QWidget):
    monitor_action = Signal(str)

    def __init__(self, parent=None):
        super().__init__(parent)
        root = QVBoxLayout(self)
        title = QLabel("Monitoring & Telegram Alerts")
        title.setObjectName("PageTitle")
        root.addWidget(title)

        top = QHBoxLayout()
        self.c_health, self.v_health, self.s_health = make_metric_card("Health Status", "-")
        self.c_tg, self.v_tg, self.s_tg = make_metric_card("Telegram Integration", "-")
        top.addWidget(self.c_health)
        top.addWidget(self.c_tg)
        root.addLayout(top)

        bar = QHBoxLayout()
        b_mon = QPushButton("Run Monitor Check")
        b_mon.setObjectName("PrimaryBtn")
        b_mon.clicked.connect(lambda: self.monitor_action.emit("run_monitor"))
        b_tg = QPushButton("Send Test Telegram Alert")
        b_tg.setObjectName("SecondaryBtn")
        b_tg.clicked.connect(lambda: self.monitor_action.emit("test_telegram"))
        bar.addWidget(b_mon)
        bar.addWidget(b_tg)
        bar.addStretch()
        root.addLayout(bar)

        card, lay = make_card("Active Alerts & Monitoring Notes")
        self.alerts_box = QPlainTextEdit()
        self.alerts_box.setReadOnly(True)
        lay.addWidget(self.alerts_box)
        root.addWidget(card, 1)

    def update_snapshot(self, s: Snapshot) -> None:
        if s.intended_state == "OFFLINE":
            self.v_health.setText("OFFLINE (Intentional)")
            set_status_color(self.v_health, "OFFLINE")
            self.s_health.setText("Expected offline alerts are suppressed.")
        elif not s.alerts:
            self.v_health.setText("HEALTHY (0 Alerts)")
            set_status_color(self.v_health, "HEALTHY")
            self.s_health.setText("All production checks passed.")
        else:
            self.v_health.setText(f"{len(s.alerts)} Active Alert(s)")
            set_status_color(self.v_health, "ERROR")
            self.s_health.setText("Review active alerts below.")

        self.v_tg.setText("CONFIGURED" if s.telegram_configured else "NOT CONFIGURED")
        set_status_color(self.v_tg, "CONFIGURED" if s.telegram_configured else "WARNING")
        self.s_tg.setText("Secrets: D:/ISHCHI/production/secrets/telegram_{bot_token,chat_id}")

        lines = list(s.alerts) if s.alerts else ["No active alerts."]
        lines.append("")
        lines.append("Note: Local scheduled monitoring runs while Windows is powered on and awake.")
        self.alerts_box.setPlainText("\n".join(lines))


class SecurityPage(QWidget):
    security_action = Signal(str)

    def __init__(self, parent=None):
        super().__init__(parent)
        root = QVBoxLayout(self)
        title = QLabel("Security, Authorization & PKI")
        title.setObjectName("PageTitle")
        root.addWidget(title)

        bar = QHBoxLayout()
        b_pre = QPushButton("Run Release Preflight & Cosign Verify")
        b_pre.setObjectName("PrimaryBtn")
        b_pre.clicked.connect(lambda: self.security_action.emit("preflight"))
        b_ren = QPushButton("Renew Authorization (Interactive Terminal)")
        b_ren.setObjectName("SuccessBtn")
        b_ren.clicked.connect(lambda: self.security_action.emit("renew"))
        bar.addWidget(b_pre)
        bar.addWidget(b_ren)
        bar.addStretch()
        root.addLayout(bar)

        self.table = QTableWidget(6, 3)
        self.table.setHorizontalHeaderLabels(["Control / Artifact", "Generation / Status", "Expiry / Detail"])
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        self.table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        root.addWidget(self.table, 1)

        note = QLabel("Owner passphrases are entered only in the interactive terminal and are never captured or persisted by this GUI.")
        root.addWidget(note)

    def update_snapshot(self, s: Snapshot) -> None:
        rows = [
            ("Runtime Authorization", f"gen={s.auth_tickets['runtime']['gen']} ({'VALID' if s.auth_tickets['runtime']['valid'] else 'EXPIRED'})", s.auth_tickets["runtime"]["expires"]),
            ("Backup Authorization", f"gen={s.auth_tickets['backup']['gen']} ({'VALID' if s.auth_tickets['backup']['valid'] else 'EXPIRED'})", s.auth_tickets["backup"]["expires"]),
            ("Migration Authorization", f"gen={s.auth_tickets['migration']['gen']} ({'VALID' if s.auth_tickets['migration']['valid'] else 'EXPIRED'})", s.auth_tickets["migration"]["expires"]),
            ("Origin TLS (emotionflow.uz)", "Active", s.tls_certs.get("tls.crt", "-")),
            ("PostgreSQL / Redis TLS", "Active", f"PG: {s.tls_certs.get('postgres.crt', '-')} | Redis: {s.tls_certs.get('redis.crt', '-')}"),
            ("Owner Recovery Keys USB", "AVAILABLE" if s.owner_keys_available else "NOT ATTACHED", "E:/ISHCHI-OWNER-KEYS/{prod-owner.key, prod-age.identity.age}"),
        ]
        for r, (a, b, c) in enumerate(rows):
            self.table.setItem(r, 0, QTableWidgetItem(a))
            self.table.setItem(r, 1, QTableWidgetItem(b))
            self.table.setItem(r, 2, QTableWidgetItem(c))


class LogsPage(QWidget):
    service_changed = Signal(str)

    def __init__(self, parent=None):
        super().__init__(parent)
        root = QVBoxLayout(self)
        title = QLabel("Live Sanitized Logs")
        title.setObjectName("PageTitle")
        root.addWidget(title)

        bar = QHBoxLayout()
        self.svc_combo = QComboBox()
        self.svc_combo.addItems(list(APPROVED_SERVICES))
        self.svc_combo.currentTextChanged.connect(self.service_changed.emit)
        self.sev_combo = QComboBox()
        self.sev_combo.addItems(["ALL", "INFO", "WARNING", "ERROR"])
        self.sev_combo.currentTextChanged.connect(self._refilter)
        self.search_box = QLineEdit()
        self.search_box.setPlaceholderText("Search logs...")
        self.search_box.textChanged.connect(self._refilter)
        self.btn_pause = QPushButton("Pause")
        self.btn_pause.setObjectName("SecondaryBtn")
        self.btn_pause.setCheckable(True)
        b_copy = QPushButton("Copy Sanitized")
        b_copy.setObjectName("SecondaryBtn")
        b_copy.clicked.connect(lambda: QApplication.clipboard().setText(self.view.toPlainText()))
        b_clear = QPushButton("Clear")
        b_clear.setObjectName("SecondaryBtn")
        b_clear.clicked.connect(self._clear)

        for w in (self.svc_combo, self.sev_combo, self.search_box, self.btn_pause, b_copy, b_clear):
            bar.addWidget(w)
        root.addLayout(bar)

        self.view = QPlainTextEdit()
        self.view.setReadOnly(True)
        self.view.setMaximumBlockCount(1500)
        root.addWidget(self.view, 1)
        self._buffer: list[str] = []

    def append_line(self, line: str) -> None:
        self._buffer.append(line)
        if len(self._buffer) > 1500:
            self._buffer = self._buffer[-1500:]
        if self._matches(line):
            self.view.appendPlainText(line)

    def _matches(self, line: str) -> bool:
        sev = self.sev_combo.currentText()
        if sev != "ALL" and sev not in line.upper():
            return False
        q = self.search_box.text().strip().lower()
        return (not q) or (q in line.lower())

    def _refilter(self) -> None:
        self.view.setPlainText("\n".join(l for l in self._buffer if self._matches(l)))

    def _clear(self) -> None:
        self._buffer.clear()
        self.view.clear()


class SettingsPage(QWidget):
    theme_changed = Signal(str)
    interval_changed = Signal(int)

    def __init__(self, cfg: ManagerConfig, parent=None):
        super().__init__(parent)
        root = QVBoxLayout(self)
        title = QLabel("Settings & Architecture")
        title.setObjectName("PageTitle")
        root.addWidget(title)

        card, lay = make_card("Appearance & Polling")
        row1 = QHBoxLayout()
        row1.addWidget(QLabel("Theme:"))
        self.theme_combo = QComboBox()
        self.theme_combo.addItems(["Dark Navy", "Light"])
        self.theme_combo.currentTextChanged.connect(self.theme_changed.emit)
        row1.addWidget(self.theme_combo)
        row1.addSpacing(20)
        row1.addWidget(QLabel("Refresh Interval:"))
        self.int_combo = QComboBox()
        self.int_combo.addItems(["5s", "10s", "30s"])
        self.int_combo.setCurrentText("10s")
        self.int_combo.currentTextChanged.connect(lambda t: self.interval_changed.emit(int(t.rstrip("s")) * 1000))
        row1.addWidget(self.int_combo)
        row1.addStretch()
        lay.addLayout(row1)
        root.addWidget(card)

        info, ilay = make_card("Configured Production Paths (Read-Only)")
        details = QPlainTextEdit()
        details.setReadOnly(True)
        details.setPlainText(
            f"Compose Project : {cfg.compose_project}\n"
            f"Docker Context  : {cfg.docker_context}\n"
            f"Production Root : {cfg.prod_root}\n"
            f"Management Dir  : {cfg.mgmt_dir}\n"
            f"Domain / Origin : {cfg.domain} -> https://{cfg.origin_host}:{cfg.origin_port}\n"
            f"USB Drive/Serial: {cfg.usb_drive_letter}: ({cfg.usb_serial})\n"
            f"USB Backups Dir : {cfg.usb_backup_dir}\n"
            f"Auto-Start GUI  : Disabled (closing or exiting never stops production)"
        )
        ilay.addWidget(details)
        root.addWidget(info, 1)
