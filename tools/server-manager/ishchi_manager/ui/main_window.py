"""Main window, background snapshot worker, and Windows system tray integration."""
import os
from pathlib import Path
from PySide6.QtCore import QThread, QTimer, Qt, Signal
from PySide6.QtGui import QAction, QIcon
from PySide6.QtWidgets import (
    QApplication,
    QFrame,
    QHBoxLayout,
    QLabel,
    QMainWindow,
    QMenu,
    QMessageBox,
    QPushButton,
    QStackedWidget,
    QSystemTrayIcon,
    QVBoxLayout,
    QWidget,
)

from ..assets import render_badge_pixmap, tray_icon_for_state
from ..collector import Snapshot, collect_snapshot
from ..config import DARK_QSS, LIGHT_QSS, ManagerConfig
from ..runner import LogStreamer, OperationRunner
from .pages import (
    BackupsPage,
    ContainersPage,
    DashboardPage,
    LogsPage,
    MonitoringPage,
    SecurityPage,
    SettingsPage,
)


class SnapshotWorker(QThread):
    ready = Signal(object)

    def __init__(self, cfg: ManagerConfig, parent=None):
        super().__init__(parent)
        self.cfg = cfg

    def run(self) -> None:
        self.ready.emit(collect_snapshot(self.cfg))


class MainWindow(QMainWindow):
    def __init__(self, cfg: ManagerConfig, parent=None):
        super().__init__(parent)
        self.cfg = cfg
        self.setWindowTitle("ISHCHI Server Manager")
        self.setMinimumSize(1000, 650)
        self.resize(1180, 740)
        self.setWindowIcon(QIcon(render_badge_pixmap(128, "ONLINE")))

        self.runner = OperationRunner(cfg, self)
        self.streamer = LogStreamer(cfg, self)
        self._worker: SnapshotWorker | None = None
        self._quitting = False

        # Central layout: Sidebar + Stacked pages
        central = QWidget()
        self.setCentralWidget(central)
        hbox = QHBoxLayout(central)
        hbox.setContentsMargins(0, 0, 0, 0)
        hbox.setSpacing(0)

        sidebar = QFrame()
        sidebar.setObjectName("Sidebar")
        sidebar.setFixedWidth(210)
        s_lay = QVBoxLayout(sidebar)
        s_lay.setContentsMargins(12, 16, 12, 16)
        s_lay.setSpacing(6)

        brand = QLabel("ISHCHI\nServer Manager")
        brand.setStyleSheet("font-size: 16px; font-weight: 700; padding: 4px 6px 12px 6px;")
        s_lay.addWidget(brand)

        self.stack = QStackedWidget()
        self.p_dash = DashboardPage(cfg)
        self.p_cont = ContainersPage()
        self.p_back = BackupsPage()
        self.p_mon = MonitoringPage()
        self.p_sec = SecurityPage()
        self.p_logs = LogsPage()
        self.p_set = SettingsPage(cfg)

        pages = [
            ("Dashboard", self.p_dash),
            ("Containers", self.p_cont),
            ("Backups", self.p_back),
            ("Monitoring", self.p_mon),
            ("Security", self.p_sec),
            ("Logs", self.p_logs),
            ("Settings", self.p_set),
        ]
        self._nav_btns: list[QPushButton] = []
        for idx, (label, page) in enumerate(pages):
            self.stack.addWidget(page)
            btn = QPushButton(label)
            btn.setObjectName("NavBtn")
            btn.clicked.connect(lambda _=False, i=idx: self._switch_page(i))
            s_lay.addWidget(btn)
            self._nav_btns.append(btn)
        s_lay.addStretch()

        hbox.addWidget(sidebar)
        hbox.addWidget(self.stack, 1)
        self._switch_page(0)

        # Wire signals
        self.p_dash.action_requested.connect(self._handle_dash_action)
        self.p_cont.view_logs_requested.connect(self._open_service_logs)
        self.p_back.backup_action.connect(self._handle_backup_action)
        self.p_mon.monitor_action.connect(self._handle_monitor_action)
        self.p_sec.security_action.connect(self._handle_security_action)
        self.p_logs.service_changed.connect(self._restart_log_stream)
        self.p_logs.btn_pause.toggled.connect(self.streamer.set_paused)
        self.p_set.theme_changed.connect(self._apply_theme)
        self.p_set.interval_changed.connect(self._set_poll_interval)

        self.runner.output_line.connect(self.p_dash.op_log.appendPlainText)
        self.runner.finished.connect(self._on_op_finished)
        self.streamer.log_line.connect(self.p_logs.append_line)

        # System Tray
        self.tray = QSystemTrayIcon(tray_icon_for_state("OFFLINE"), self)
        self.tray.setToolTip("ISHCHI Server Manager")
        tray_menu = QMenu(self)
        for text, slot in (
            ("Open Dashboard", self._show_dashboard),
            ("Start Server", lambda: self._handle_dash_action("start")),
            ("Stop Server", lambda: self._handle_dash_action("stop")),
            ("Restart Server", lambda: self._handle_dash_action("restart")),
            ("Create Backup", lambda: self._handle_dash_action("backup")),
            ("Server Status", self.refresh_now),
        ):
            act = QAction(text, self)
            act.triggered.connect(slot)
            tray_menu.addAction(act)
        tray_menu.addSeparator()
        act_exit = QAction("Exit Manager", self)
        act_exit.triggered.connect(self._exit_manager)
        tray_menu.addAction(act_exit)
        self.tray.setContextMenu(tray_menu)
        self.tray.activated.connect(lambda r: self._show_dashboard() if r == QSystemTrayIcon.ActivationReason.DoubleClick else None)
        self.tray.show()

        # Polling timer
        self.timer = QTimer(self)
        self.timer.timeout.connect(self.refresh_now)
        self.timer.start(10000)
        self._apply_theme("Dark Navy")
        QTimer.singleShot(200, self.refresh_now)

    def _switch_page(self, idx: int) -> None:
        self.stack.setCurrentIndex(idx)
        for i, b in enumerate(self._nav_btns):
            b.setProperty("active", "true" if i == idx else "false")
            b.style().unpolish(b)
            b.style().polish(b)
        if self.stack.widget(idx) is self.p_logs:
            self._restart_log_stream(self.p_logs.svc_combo.currentText())

    def _apply_theme(self, name: str) -> None:
        QApplication.instance().setStyleSheet(DARK_QSS if name == "Dark Navy" else LIGHT_QSS)

    def _set_poll_interval(self, ms: int) -> None:
        self.timer.start(ms)

    def refresh_now(self) -> None:
        if self._worker is not None and self._worker.isRunning():
            return
        self._worker = SnapshotWorker(self.cfg, self)
        self._worker.ready.connect(self._apply_snapshot)
        self._worker.start()

    def _apply_snapshot(self, s: Snapshot) -> None:
        for p in (self.p_dash, self.p_cont, self.p_back, self.p_mon, self.p_sec):
            p.update_snapshot(s)
        self.tray.setIcon(tray_icon_for_state(s.actual_state))
        self.tray.setToolTip(f"ISHCHI Server Manager — {s.actual_state} (Intended: {s.intended_state})")

    def _run_op(self, fn) -> None:
        if self.runner.is_running():
            QMessageBox.warning(self, "Operation In Progress", "Another operation is already running.")
            return
        self.p_dash.set_busy(True)
        try:
            fn()
        except Exception as exc:
            self.p_dash.set_busy(False)
            QMessageBox.critical(self, "Operation Error", str(exc))

    def _on_op_finished(self, code: int, op: str) -> None:
        self.p_dash.set_busy(False)
        if code != 0 and op == "stop-server.ps1":
            ans = QMessageBox.question(
                self,
                "Shutdown Backup Failed",
                "Controlled stop aborted because the shutdown backup failed.\n\nStop production DB/Redis WITHOUT a fresh shutdown backup?",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.No,
            )
            if ans == QMessageBox.StandardButton.Yes:
                self._run_op(lambda: self.runner.run_ps_script("stop-server.ps1", ["-ForceStopWithoutBackup"]))
                return
        elif code != 0:
            QMessageBox.warning(self, "Operation Failed", f"{op} exited with code {code}. See Operation Output for details.")
        self.refresh_now()

    def _handle_dash_action(self, act: str) -> None:
        if act == "refresh":
            self.refresh_now()
        elif act == "start":
            self._run_op(lambda: self.runner.run_ps_script("start-server.ps1"))
        elif act == "stop":
            if QMessageBox.question(self, "Confirm Stop", "Stop production server (with encrypted shutdown backup)?") == QMessageBox.StandardButton.Yes:
                self._run_op(lambda: self.runner.run_ps_script("stop-server.ps1"))
        elif act == "restart":
            if QMessageBox.question(self, "Confirm Restart", "Perform controlled shutdown + backup + startup?") == QMessageBox.StandardButton.Yes:
                self._run_op(lambda: self.runner.run_ps_script("restart-server.ps1"))
        elif act == "backup":
            self._run_op(lambda: self.runner.run_ps_script("backup-server.ps1"))

    def _open_service_logs(self, service: str) -> None:
        self.p_logs.svc_combo.setCurrentText(service)
        self._switch_page(5)

    def _restart_log_stream(self, service: str) -> None:
        self.p_logs._clear()
        try:
            self.streamer.start_stream(service)
        except Exception as exc:
            self.p_logs.append_line(f"[LOG STREAM ERROR] {exc}")

    def _handle_backup_action(self, act: str, ckpt: str) -> None:
        if act == "backup":
            self._handle_dash_action("backup")
        elif act == "verify":
            if not ckpt:
                QMessageBox.information(self, "Verify Backup", "No checkpoint available.")
                return
            self._switch_page(0)
            self._run_op(lambda: self.runner.run_deploy_python(f"verify {ckpt}", "production_backup.py", ["verify", ckpt]))
        elif act == "sync_ledger":
            self._switch_page(0)
            self._run_op(lambda: self.runner.run_ps_script("backup-server.ps1", ["-SyncLedgerOnly"]))
        elif act == "open_dir":
            os.startfile(str(self.cfg.prod_root / "backups"))

    def _handle_monitor_action(self, act: str) -> None:
        self._switch_page(0)
        if act == "run_monitor":
            self._run_op(lambda: self.runner.run_ps_script("monitor-server.ps1"))
        elif act == "test_telegram":
            self._run_op(lambda: self.runner.run_deploy_python("test-telegram", "production_maintenance.py", ["--openssl", str(self.cfg.openssl_exe), "test-telegram"]))

    def _handle_security_action(self, act: str) -> None:
        if act == "preflight":
            self._switch_page(0)
            self._run_op(lambda: self.runner.run_deploy_python("release-preflight", "production_preflight.py", ["--release", "--openssl", str(self.cfg.openssl_exe), "--cosign", str(self.cfg.cosign_exe)]))
        elif act == "renew":
            self.runner.launch_interactive_renewal("")

    def _show_dashboard(self) -> None:
        self.showNormal()
        self.activateWindow()
        self._switch_page(0)

    def _exit_manager(self) -> None:
        self._quitting = True
        self.streamer.stop_stream()
        self.tray.hide()
        QApplication.instance().quit()

    def closeEvent(self, event) -> None:
        if self._quitting:
            event.accept()
        else:
            event.ignore()
            self.hide()
            self.tray.showMessage("ISHCHI Server Manager", "Minimized to system tray. Production server state is unchanged.", QSystemTrayIcon.MessageIcon.Information, 2500)
