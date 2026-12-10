"""Windows Launcher for CliniView DICOM Web."""
from __future__ import annotations

import os
import socket
import subprocess
import sys
import time
import urllib.request
import webbrowser
from pathlib import Path


def get_app_dir() -> Path:
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parent


def is_port_open(host: str = "127.0.0.1", port: int = 8080) -> bool:
    try:
        with socket.create_connection((host, port), timeout=0.6):
            return True
    except OSError:
        return False


def wait_for_health(url: str = "http://127.0.0.1:8080/api/health", timeout_s: float = 25.0) -> bool:
    deadline = time.time() + timeout_s
    while time.time() < deadline:
        try:
            with urllib.request.urlopen(url, timeout=1.5) as resp:
                if resp.status == 200:
                    return True
        except Exception:
            time.sleep(0.5)
    return False


def main() -> int:
    app_dir = get_app_dir()
    os.chdir(app_dir)
    url = "http://127.0.0.1:8080"

    if is_port_open("127.0.0.1", 8080):
        print("CliniView DICOM Web is already running. Opening browser...")
        webbrowser.open(url)
        return 0

    venv_py = app_dir / ".venv" / "Scripts" / "python.exe"
    if not venv_py.exists():
        print(f"[ERROR] Virtual environment not found at: {venv_py}")
        print("Please run CliniView_Installer.exe first to install dependencies.")
        input("Press Enter to exit...")
        return 1

    print("============================================================")
    print("  CliniView DICOM Web - Local PACS & Diagnostic Workstation")
    print("============================================================")
    print(f"Starting server from: {app_dir}")
    print("Web UI: http://127.0.0.1:8080  |  DB Manager: http://127.0.0.1:8080/db_manager")
    print("Keep this window open while using CliniView DICOM Web.")

    proc = subprocess.Popen(
        [str(venv_py), "-m", "uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8080"],
        cwd=str(app_dir),
    )

    if wait_for_health():
        webbrowser.open(url)
    else:
        print("[WARN] Server took longer than expected to respond; opening browser anyway...")
        webbrowser.open(url)

    try:
        return proc.wait()
    except KeyboardInterrupt:
        proc.terminate()
        return 0


if __name__ == "__main__":
    raise SystemExit(main())
