# ISHCHI Server Manager — User Guide

**ISHCHI Server Manager** is the native Windows desktop control panel for the on-demand `ishchi-production` stack (`emotionflow.uz`, `127.0.0.1:8443`).

## Launching & Closing
- Double-click **ISHCHI Server Manager** on your Desktop (`D:\ISHCHI\production\management\app\ISHCHI Server Manager.exe`).
- Opening the GUI **never** automatically starts production containers.
- Clicking the window **X** minimizes the app to the Windows System Tray without stopping production.
- Clicking **Exit Manager** in the tray menu closes the GUI without starting or stopping any container.

## Pages
1. **Dashboard**: Live intended/actual state, private HTTPS readiness (`127.0.0.1:8443`), Host CPU/RAM/Disk, Docker container health, latest backup, USB drive verification, auth/TLS expiry, Cloudflared status, and prominent Start / Stop / Restart / Backup / Refresh controls with real-time sanitized output.
2. **Containers**: Live status, health, CPU, RAM, restart count, and image identity for `gateway`, `backend`, `postgres-production`, and `redis-production`, plus one-click jump to service logs.
3. **Backups**: Lists encrypted checkpoints, manifest integrity, USB serial/FAT32 capacity, and erasure ledger sequence (`Create Encrypted Backup`, `Verify Selected Checkpoint`, `Sync Erasure Ledger`, `Open Backup Folder`). Live one-click restore into production is intentionally disabled; use `deploy\production_restore.py`.
4. **Monitoring**: Displays active alerts, health status, and Telegram configuration (`Run Monitor Check`, `Send Test Telegram Alert`). Respects intentional `OFFLINE` state.
5. **Security**: Shows `runtime`, `backup`, and `migration` authorization generation/expiry, TLS certificate dates, and USB recovery key availability. **Renew Authorization** opens an interactive terminal for `E:\ISHCHI-OWNER-KEYS\prod-owner.key` without capturing passphrases in the GUI.
6. **Logs**: Real-time sanitized log streaming with service selection, search, severity filter (`ALL`/`INFO`/`WARNING`/`ERROR`), Pause/Resume, and Copy Sanitized.
7. **Settings**: Switch between **Dark Navy** and **Light** themes and adjust polling interval (`5s`/`10s`/`30s`).
