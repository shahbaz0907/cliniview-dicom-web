"""Hidden Background Launcher & System Tray Controller for CliniView DICOM Web."""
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


def stop_server_process(proc: subprocess.Popen | None) -> None:
    if proc is None:
        return
    try:
        if proc.poll() is None:
            if os.name == "nt":
                subprocess.run(
                    ["taskkill", "/F", "/T", "/PID", str(proc.pid)],
                    creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                    capture_output=True,
                    check=False,
                )
            else:
                proc.terminate()
    except Exception:
        pass


def load_tray_icon(app_dir: Path):
    from PIL import Image

    for p in (
        app_dir / "data" / "custom_shortcut.ico",
        app_dir / "static" / "app_icon.png",
        app_dir / "static" / "app_icon.ico",
    ):
        if p.exists():
            try:
                return Image.open(p).convert("RGBA").resize((64, 64), Image.Resampling.LANCZOS)
            except Exception:
                pass
    return Image.new("RGBA", (64, 64), (2, 132, 199, 255))


def main() -> int:
    app_dir = get_app_dir()
    os.chdir(app_dir)
    url = "http://127.0.0.1:8080"

    if is_port_open("127.0.0.1", 8080):
        webbrowser.open(url)
        return 0

    venv_py = app_dir / ".venv" / "Scripts" / "python.exe"
    if not venv_py.exists():
        try:
            import tkinter as tk
            from tkinter import messagebox

            r = tk.Tk()
            r.withdraw()
            messagebox.showerror(
                "CliniView DICOM Web",
                f"Virtual environment not found at:\n{venv_py}\n\nPlease run CliniView_Installer.exe first.",
            )
        except Exception:
            pass
        return 1

    log_dir = app_dir / "data"
    log_dir.mkdir(parents=True, exist_ok=True)
    log_file = open(log_dir / "server.log", "a", encoding="utf-8", errors="ignore")

    no_win = getattr(subprocess, "CREATE_NO_WINDOW", 0) if os.name == "nt" else 0
    proc = subprocess.Popen(
        [str(venv_py), "-m", "uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8080"],
        cwd=str(app_dir),
        stdout=log_file,
        stderr=log_file,
        creationflags=no_win,
    )

    wait_for_health()
    webbrowser.open(url)

    try:
        import pystray

        def on_open(icon, item):
            webbrowser.open(url)

        def on_dbm(icon, item):
            webbrowser.open(f"{url}/db_manager")

        def on_quit(icon, item):
            stop_server_process(proc)
            icon.stop()

        tray = pystray.Icon(
            "CliniViewDICOMWeb",
            load_tray_icon(app_dir),
            "CliniView DICOM Web (Running on :8080)",
            menu=pystray.Menu(
                pystray.MenuItem("Open CliniView Workstation", on_open, default=True),
                pystray.MenuItem("Open Database Manager (/db_manager)", on_dbm),
                pystray.Menu.SEPARATOR,
                pystray.MenuItem("Quit & Stop Server", on_quit),
            ),
        )
        tray.run()
    except Exception:
        try:
            proc.wait()
        except KeyboardInterrupt:
            pass
    finally:
        stop_server_process(proc)
        try:
            log_file.close()
        except Exception:
            pass
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
