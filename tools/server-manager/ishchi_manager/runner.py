"""Asynchronous QProcess orchestration for approved PowerShell/Python operations and live logs."""
import subprocess
from PySide6.QtCore import QObject, QProcess, Signal

from .config import APPROVED_SERVICES, ManagerConfig
from .redaction import redact_text


class OperationRunner(QObject):
    output_line = Signal(str)
    finished = Signal(int, str)

    def __init__(self, cfg: ManagerConfig, parent=None):
        super().__init__(parent)
        self.cfg = cfg
        self._proc: QProcess | None = None
        self._current_op = ""

    def is_running(self) -> bool:
        return self._proc is not None and self._proc.state() != QProcess.ProcessState.NotRunning

    def run_ps_script(self, script_name: str, extra_args: list[str] | None = None) -> None:
        script = self.cfg.script_path(script_name)
        args = ["-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(script), *(extra_args or [])]
        self._start_process(script_name, "powershell.exe", args)

    def run_deploy_python(self, label: str, script_rel: str, extra_args: list[str] | None = None) -> None:
        target = (self.cfg.repo_root / "deploy" / script_rel).resolve()
        if not target.is_file() or (self.cfg.repo_root / "deploy").resolve() not in target.parents:
            raise ValueError(f"Unapproved deploy script: {script_rel}")
        args = ["-B", str(target), *(extra_args or [])]
        self._start_process(label, str(self.cfg.python_exe), args)

    def _start_process(self, label: str, program: str, args: list[str]) -> None:
        if self.is_running():
            raise RuntimeError(f"Operation '{self._current_op}' is already running.")
        self._current_op = label
        proc = QProcess(self)
        proc.setProcessChannelMode(QProcess.ProcessChannelMode.MergedChannels)
        proc.readyReadStandardOutput.connect(lambda: self._emit_ready(proc))
        proc.finished.connect(lambda code, _st: self._on_finished(code))
        self._proc = proc
        self.output_line.emit(f"[START] {label}")
        proc.start(program, args)

    def _emit_ready(self, proc: QProcess) -> None:
        raw = bytes(proc.readAllStandardOutput()).decode("utf-8", errors="replace")
        for line in raw.splitlines():
            self.output_line.emit(redact_text(line))

    def _on_finished(self, code: int) -> None:
        if self._proc is not None:
            self._emit_ready(self._proc)
        op = self._current_op
        self._current_op = ""
        self._proc = None
        self.output_line.emit(f"[DONE] {op} (exit={code})")
        self.finished.emit(code, op)

    def launch_interactive_renewal(self, purpose: str = "") -> None:
        script = self.cfg.script_path("renew-authorization.ps1")
        args = ["powershell.exe", "-NoProfile", "-NoExit", "-ExecutionPolicy", "Bypass", "-File", str(script)]
        if purpose in ("runtime", "backup", "migration", "all"):
            args.extend(["-Purpose", purpose])
        subprocess.Popen(args, creationflags=getattr(subprocess, "CREATE_NEW_CONSOLE", 0))


class LogStreamer(QObject):
    log_line = Signal(str)
    stopped = Signal()

    def __init__(self, cfg: ManagerConfig, parent=None):
        super().__init__(parent)
        self.cfg = cfg
        self._proc: QProcess | None = None
        self._paused = False

    def set_paused(self, paused: bool) -> None:
        self._paused = paused

    def start_stream(self, service: str, tail: int = 200) -> None:
        if service not in APPROVED_SERVICES:
            raise ValueError(f"Unapproved service: {service}")
        self.stop_stream()
        cname = f"{self.cfg.compose_project}-{service}-1"
        proc = QProcess(self)
        proc.setProcessChannelMode(QProcess.ProcessChannelMode.MergedChannels)
        proc.readyReadStandardOutput.connect(lambda: self._on_data(proc))
        proc.finished.connect(lambda _c, _s: self.stopped.emit())
        self._proc = proc
        proc.start("docker", ["--context", self.cfg.docker_context, "logs", "-f", "--tail", str(tail), cname])

    def stop_stream(self) -> None:
        if self._proc is not None:
            self._proc.kill()
            self._proc.waitForFinished(1500)
            self._proc = None

    def _on_data(self, proc: QProcess) -> None:
        raw = bytes(proc.readAllStandardOutput()).decode("utf-8", errors="replace")
        if self._paused:
            return
        for line in raw.splitlines():
            self.log_line.emit(redact_text(line))
