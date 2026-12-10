@echo off
setlocal enabledelayedexpansion
cd /d "%~dp0"

:: ============================================================
:: 0. Auto-elevate to Administrator if not already elevated
:: ============================================================
net session >nul 2>&1
if not %errorlevel% == 0 (
    echo Requesting Administrator privileges...
    powershell -NoProfile -ExecutionPolicy Bypass -Command "Start-Process -FilePath '%~f0' -Verb RunAs"
    exit /b
)

echo ============================================================
echo   CliniView DICOM Web - Windows Installer
echo ============================================================
echo.

:: ============================================================
:: 1. Ensure Python 3.10+ is installed and on PATH
:: ============================================================
set "PYTHON_EXE="
for /f "delims=" %%P in ('where python 2^>nul') do (
    if not defined PYTHON_EXE (
        "%%P" -c "import sys; raise SystemExit(0 if sys.version_info >= (3,10) else 1)" >nul 2>&1
        if !errorlevel! == 0 set "PYTHON_EXE=%%P"
    )
)

if not defined PYTHON_EXE (
    for %%D in (
        "%ProgramFiles%\Python313\python.exe"
        "%ProgramFiles%\Python312\python.exe"
        "%ProgramFiles%\Python311\python.exe"
        "%ProgramFiles%\Python310\python.exe"
        "%LocalAppData%\Programs\Python\Python313\python.exe"
        "%LocalAppData%\Programs\Python\Python312\python.exe"
        "%LocalAppData%\Programs\Python\Python311\python.exe"
        "%LocalAppData%\Programs\Python\Python310\python.exe"
    ) do (
        if not defined PYTHON_EXE if exist %%D set "PYTHON_EXE=%%~D"
    )
)

if not defined PYTHON_EXE (
    echo [0/4] Python 3.10+ not found. Downloading and installing Python 3.12...
    where winget >nul 2>&1
    if !errorlevel! == 0 (
        winget install -e --id Python.Python.3.12 --scope machine --silent --accept-package-agreements --accept-source-agreements
    )
    if not exist "%ProgramFiles%\Python312\python.exe" if not exist "%LocalAppData%\Programs\Python\Python312\python.exe" (
        echo       Downloading Python 3.12.8 installer from python.org...
        set "PY_INSTALLER=%TEMP%\python-3.12.8-amd64.exe"
        powershell -NoProfile -ExecutionPolicy Bypass -Command "[Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12; Invoke-WebRequest -Uri 'https://www.python.org/ftp/python/3.12.8/python-3.12.8-amd64.exe' -OutFile '%TEMP%\python-3.12.8-amd64.exe'"
        if not exist "%TEMP%\python-3.12.8-amd64.exe" (
            echo [ERROR] Failed to download Python installer. Check your internet connection.
            pause
            exit /b 1
        )
        echo       Installing Python 3.12.8 silently for all users...
        "%TEMP%\python-3.12.8-amd64.exe" /quiet InstallAllUsers=1 PrependPath=1 Include_pip=1 Include_test=0
        del "%TEMP%\python-3.12.8-amd64.exe" >nul 2>&1
    )

    for %%D in (
        "%ProgramFiles%\Python312\python.exe"
        "%LocalAppData%\Programs\Python\Python312\python.exe"
    ) do (
        if not defined PYTHON_EXE if exist %%D set "PYTHON_EXE=%%~D"
    )
)

if not defined PYTHON_EXE (
    echo [ERROR] Could not locate or install Python 3.10+. Please install Python manually and retry.
    pause
    exit /b 1
)

for %%I in ("%PYTHON_EXE%") do set "PYTHON_DIR=%%~dpI"
set "PYTHON_DIR=%PYTHON_DIR:~0,-1%"
set "PYTHON_SCRIPTS=%PYTHON_DIR%\Scripts"

echo       Using Python: %PYTHON_EXE%

:: Update System PATH and current session PATH if Python/Scripts are missing
powershell -NoProfile -ExecutionPolicy Bypass -Command "$pDir = '%PYTHON_DIR%'; $sDir = '%PYTHON_SCRIPTS%'; $appDir = '%~dp0'.TrimEnd('\'); $cur = [Environment]::GetEnvironmentVariable('Path', 'Machine'); $parts = $cur -split ';' | Where-Object { $_ -ne '' }; $changed = $false; foreach ($d in @($pDir, $sDir)) { if ($parts -notcontains $d) { $parts += $d; $changed = $true } }; if ($changed) { [Environment]::SetEnvironmentVariable('Path', ($parts -join ';'), 'Machine'); Write-Host '       Updated System PATH with Python directories.' }; [Environment]::SetEnvironmentVariable('CLINIVIEW_DICOM_HOME', $appDir, 'Machine')"
set "PATH=%PYTHON_DIR%;%PYTHON_SCRIPTS%;%PATH%"

:: ============================================================
:: 2. Create or repair virtual environment
:: ============================================================
if exist ".venv\Scripts\python.exe" (
    ".venv\Scripts\python.exe" -m pip --version >nul 2>&1 && ".venv\Scripts\pip.exe" --version >nul 2>&1
    if errorlevel 1 (
        echo [1/4] Detected moved or broken virtual environment. Recreating .venv...
        rmdir /s /q ".venv"
    )
)

if not exist ".venv\Scripts\python.exe" (
    echo [1/4] Creating Python virtual environment...
    "%PYTHON_EXE%" -m venv .venv
    if errorlevel 1 (
        echo [ERROR] Failed to create virtual environment.
        pause
        exit /b 1
    )
) else (
    echo [1/4] Virtual environment already exists.
)

:: ============================================================
:: 3. Install required Python packages
:: ============================================================
echo [2/4] Installing required packages...
".venv\Scripts\python.exe" -m pip install --upgrade pip >nul
".venv\Scripts\python.exe" -m pip install -r requirements.txt
if errorlevel 1 (
    echo [ERROR] Failed to install Python dependencies.
    pause
    exit /b 1
)

if not exist ".env" (
    copy ".env.example" ".env" >nul
    echo [3/4] Created .env configuration from .env.example.
) else (
    echo [3/4] Existing .env preserved.
)

:: ============================================================
:: 4. Configure Windows Firewall & Desktop Shortcut
:: ============================================================
echo [4/4] Configuring Windows Firewall and Desktop Shortcut...
netsh advfirewall firewall delete rule name="CliniView DICOM SCP 104" >nul 2>&1
netsh advfirewall firewall add rule name="CliniView DICOM SCP 104" dir=in action=allow protocol=TCP localport=104 >nul
netsh advfirewall firewall delete rule name="CliniView Web UI 8080" >nul 2>&1
netsh advfirewall firewall add rule name="CliniView Web UI 8080" dir=in action=allow protocol=TCP localport=8080 >nul
echo       Firewall rules added for TCP ports 104 and 8080.

powershell -NoProfile -Command "$ws = New-Object -ComObject WScript.Shell; $s = $ws.CreateShortcut([Environment]::GetFolderPath('Desktop') + '\CliniView DICOM Web.lnk'); $exe = '%~dp0CliniView_DICOM_Web.exe'; if (Test-Path $exe) { $s.TargetPath = $exe } else { $s.TargetPath = '%~dp0start_server.bat' }; $s.WorkingDirectory = '%~dp0'; $cIco = '%~dp0data\custom_shortcut.ico'; $dIco = '%~dp0static\app_icon.ico'; if (Test-Path $cIco) { $s.IconLocation = $cIco + ',0' } elseif (Test-Path $dIco) { $s.IconLocation = $dIco + ',0' }; $s.Save()" >nul 2>&1
echo       Desktop shortcut created: CliniView DICOM Web.lnk

echo.
echo ============================================================
echo   Installation Complete!
echo   Double-click "CliniView DICOM Web" on your Desktop
echo   or run start_server.bat to launch the software.
echo ============================================================
pause
