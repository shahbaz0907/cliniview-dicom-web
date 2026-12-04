@echo off
cd /d "%~dp0"

if not exist ".venv\Scripts\python.exe" (
    echo Virtual environment not found. Running install_windows.bat first...
    call install_windows.bat
)

:: If server is already running on port 8080, just open the browser and exit
powershell -NoProfile -Command "try { $r = Invoke-WebRequest -Uri 'http://127.0.0.1:8080/api/status' -UseBasicParsing -TimeoutSec 1; if ($r.StatusCode -eq 200) { exit 0 } else { exit 1 } } catch { exit 1 }" >nul 2>&1
if %errorlevel% == 0 (
    echo GE LOGIQ Totus Web DICOM Workstation is already running. Opening browser...
    start "" "http://localhost:8080"
    exit /b 0
)

echo Starting GE LOGIQ Totus Web DICOM Workstation...
echo Web UI: http://localhost:8080
echo Press Ctrl+C in this window to stop the server.
echo.

:: Wait until the server is listening on port 8080 before opening the browser
start /b "" powershell -NoProfile -Command "for ($i=0; $i -lt 40; $i++) { try { $r = Invoke-WebRequest -Uri 'http://127.0.0.1:8080/api/status' -UseBasicParsing -TimeoutSec 1; if ($r.StatusCode -eq 200) { Start-Process 'http://localhost:8080'; break } } catch {}; Start-Sleep -Milliseconds 500 }"

".venv\Scripts\python.exe" -m uvicorn app.main:app --host 0.0.0.0 --port 8080
pause
