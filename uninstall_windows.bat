@echo off
title CliniView DICOM Web - Uninstaller
echo ============================================================
echo   CliniView DICOM Web - Windows Uninstaller
echo ============================================================
echo.
if exist "%~dp0CliniView_Uninstaller.exe" (
    start "" "%~dp0CliniView_Uninstaller.exe"
    exit /b 0
)
echo [1/4] Stopping running server on port 8080...
taskkill /F /IM CliniView_DICOM_Web.exe >nul 2>&1
powershell -NoProfile -Command "Get-NetTCPConnection -LocalPort 8080 -ErrorAction SilentlyContinue | ForEach-Object { Stop-Process -Id $_.OwningProcess -Force -ErrorAction SilentlyContinue }" >nul 2>&1
echo [2/4] Removing Desktop and Start Menu shortcuts...
powershell -NoProfile -Command "$d=[Environment]::GetFolderPath('Desktop'); $s=[Environment]::GetFolderPath('Programs'); foreach($dir in @($d,$s)){ foreach($n in @('CliniView DICOM Web.lnk','CliniView_DICOM_Web.lnk','GE LOGIQ Totus Web DICOM.lnk')){ $p=Join-Path $dir $n; if(Test-Path $p){Remove-Item $p -Force} } }" >nul 2>&1
echo [3/4] Removing Firewall rules...
netsh advfirewall firewall delete rule name="CliniView Web UI 8080" >nul 2>&1
netsh advfirewall firewall delete rule name="CliniView DICOM SCP 104" >nul 2>&1
echo [4/4] Removing .venv...
if exist "%~dp0.venv" rmdir /s /q "%~dp0.venv"
echo.
echo Uninstall complete! Your data\ folder was preserved. You may delete the folder manually if desired.
pause
