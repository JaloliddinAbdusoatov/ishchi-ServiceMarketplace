$ErrorActionPreference = "Stop"
$proj = "D:\Project\ishchi\tools\server-manager"
$py = "$proj\.venv\Scripts\python.exe"
$pyi = "$proj\.venv\Scripts\pyinstaller.exe"
$installDir = "D:\ISHCHI\production\management\app"
$buildWork = "$proj\.build"
$env:PYTHONDONTWRITEBYTECODE = "1"

# 1. Freeze pinned dependencies
& $py -m pip freeze | Set-Content "$proj\requirements.txt" -Encoding Ascii

# 2. Generate application icon (.png + .ico)
& $py -B -c "import sys; sys.path.insert(0, r'$proj'); from pathlib import Path; from PySide6.QtWidgets import QApplication; app = QApplication([]); from ishchi_manager.assets import ensure_app_icons; png, ico = ensure_app_icons(Path(r'$proj\assets')); print('ICONS:', png, ico)"
if ($LASTEXITCODE -ne 0) { throw "Icon generation failed" }

# 3. Run GUI unit tests
& $py -B -m pytest -q "$proj\tests\test_server_manager.py"
if ($LASTEXITCODE -ne 0) { throw "Unit tests failed" }

# 4. Package with PyInstaller into D:\ISHCHI\production\management\app
if (Test-Path $buildWork) { Remove-Item -Recurse -Force $buildWork }
$distRoot = "D:\ISHCHI\production\management\_dist_tmp"
if (Test-Path $distRoot) { Remove-Item -Recurse -Force $distRoot }

& $pyi --noconfirm --clean --onedir --windowed `
    --name "ISHCHI Server Manager" `
    --icon "$proj\assets\ishchi-server-manager.ico" `
    --distpath $distRoot `
    --workpath "$buildWork\work" `
    --specpath "$buildWork" `
    "$proj\app.py"
if ($LASTEXITCODE -ne 0) { throw "PyInstaller build failed" }

if (Test-Path $installDir) { Remove-Item -Recurse -Force $installDir }
Move-Item "$distRoot\ISHCHI Server Manager" $installDir
Remove-Item -Recurse -Force $distRoot
Remove-Item -Recurse -Force $buildWork

# 5. Replace 7 individual Desktop shortcuts with unified ISHCHI Server Manager shortcut
$desktop = [Environment]::GetFolderPath("Desktop")
$oldFolder = Join-Path $desktop "ISHCHI Server"
if (Test-Path $oldFolder) {
    Remove-Item -Recurse -Force $oldFolder
    Write-Host "REMOVED_OLD_SHORTCUT_FOLDER: $oldFolder"
}
$wsh = New-Object -ComObject WScript.Shell
$lnk = Join-Path $desktop "ISHCHI Server Manager.lnk"
$sc = $wsh.CreateShortcut($lnk)
$sc.TargetPath = "$installDir\ISHCHI Server Manager.exe"
$sc.WorkingDirectory = $installDir
$sc.IconLocation = "$installDir\ISHCHI Server Manager.exe,0"
$sc.Description = "ISHCHI On-Demand Production Server Manager"
$sc.Save()
Write-Host "BUILD_AND_SHORTCUT_PASS: $lnk" -ForegroundColor Green
