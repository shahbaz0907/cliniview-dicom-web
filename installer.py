"""Windows Installer Wizard for CliniView DICOM Web."""
from __future__ import annotations

import os
import shutil
import subprocess
import sys
from pathlib import Path


def get_app_dir() -> Path:
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parent


def find_python() -> str | None:
    for cmd in ("py", "python", "python3"):
        found = shutil.which(cmd)
        if not found:
            continue
        try:
            args = [found, "-3", "--version"] if cmd == "py" else [found, "--version"]
            res = subprocess.run(args, capture_output=True, text=True, timeout=5)
            if res.returncode == 0 and "Python 3." in (res.stdout + res.stderr):
                return f"{found} -3" if cmd == "py" else found
        except Exception:
            pass
    return None


def create_shortcut(app_dir: Path, log_fn) -> None:
    custom_ico = app_dir / "data" / "custom_shortcut.ico"
    default_ico = app_dir / "static" / "app_icon.ico"
    ico_path = custom_ico if custom_ico.exists() else default_ico

    exe_target = app_dir / "CliniView_DICOM_Web.exe"
    bat_target = app_dir / "start_server.bat"
    target = exe_target if exe_target.exists() else bat_target

    ico_str = str(ico_path).replace("'", "''")
    target_str = str(target).replace("'", "''")
    work_str = str(app_dir).replace("'", "''")

    ps = (
        "$ws = New-Object -ComObject WScript.Shell;"
        "$desktop = [Environment]::GetFolderPath('Desktop');"
        "$startMenu = [Environment]::GetFolderPath('Programs');"
        "foreach ($dir in @($desktop, $startMenu)) {"
        "  $oldLnk = Join-Path $dir 'GE LOGIQ Totus Web DICOM.lnk';"
        "  if (Test-Path $oldLnk) { Remove-Item $oldLnk -Force -ErrorAction SilentlyContinue };"
        "  $lnk = Join-Path $dir 'CliniView DICOM Web.lnk';"
        "  $sc = $ws.CreateShortcut($lnk);"
        f"  $sc.TargetPath = '{target_str}';"
        f"  $sc.WorkingDirectory = '{work_str}';"
        "  $sc.Description = 'Launch CliniView DICOM Web Workstation';"
        f"  if (Test-Path '{ico_str}') {{ $sc.IconLocation = '{ico_str},0'; }}"
        "  $sc.Save();"
        "}"
    )
    subprocess.run(["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command", ps], check=False)
    log_fn(f"[OK] Desktop & Start Menu shortcuts created using icon: {ico_path.name}")


def run_install(log_fn) -> bool:
    app_dir = get_app_dir()
    os.chdir(app_dir)
    log_fn("============================================================")
    log_fn("  CliniView DICOM Web - Windows Setup Wizard")
    log_fn("============================================================")
    log_fn(f"Install folder: {app_dir}")

    # [1/5] Python check
    log_fn("[1/5] Checking Python 3 installation...")
    py_cmd = find_python()
    if not py_cmd:
        log_fn("Python 3 not found. Attempting automatic install via winget...")
        subprocess.run(
            ["winget", "install", "-e", "--id", "Python.Python.3.12", "--silent", "--accept-package-agreements", "--accept-source-agreements"],
            check=False,
        )
        py_cmd = find_python()
    if not py_cmd:
        log_fn("[ERROR] Python 3.10+ is required. Please install Python from python.org and re-run.")
        return False
    log_fn(f"[OK] Found Python: {py_cmd}")

    # [2/5] Virtual environment
    log_fn("[2/5] Setting up Python virtual environment (.venv)...")
    venv_dir = app_dir / ".venv"
    venv_py = venv_dir / "Scripts" / "python.exe"
    if not venv_py.exists():
        if venv_dir.exists():
            shutil.rmtree(venv_dir, ignore_errors=True)
        cmd = py_cmd.split() + ["-m", "venv", str(venv_dir)]
        res = subprocess.run(cmd, cwd=str(app_dir))
        if res.returncode != 0:
            log_fn("[ERROR] Failed to create .venv.")
            return False
    log_fn("[OK] Virtual environment ready.")

    # [3/5] Requirements
    log_fn("[3/5] Installing required packages from requirements.txt...")
    req = app_dir / "requirements.txt"
    if req.exists():
        res = subprocess.run([str(venv_py), "-m", "pip", "install", "--upgrade", "pip"], cwd=str(app_dir))
        res2 = subprocess.run([str(venv_py), "-m", "pip", "install", "-r", str(req)], cwd=str(app_dir))
        if res2.returncode != 0:
            log_fn("[ERROR] Failed to install dependencies.")
            return False
    log_fn("[OK] Dependencies installed.")

    # [4/5] Firewall rules
    log_fn("[4/5] Configuring Windows Firewall rules (Ports 8080 & 104)...")
    for name, port in (("CliniView Web UI 8080", "8080"), ("CliniView DICOM SCP 104", "104")):
        subprocess.run(
            ["netsh", "advfirewall", "firewall", "add", "rule", f"name={name}", "dir=in", "action=allow", "protocol=TCP", f"localport={port}"],
            capture_output=True,
            check=False,
        )
    log_fn("[OK] Firewall rules configured (if run with admin rights).")

    # [5/5] Desktop & Start Menu Shortcuts
    log_fn("[5/5] Creating Desktop & Start Menu shortcuts...")
    create_shortcut(app_dir, log_fn)
    log_fn("============================================================")
    log_fn("  Installation Complete! Double-click 'CliniView DICOM Web'")
    log_fn("  on your Desktop to launch the workstation.")
    log_fn("============================================================")
    return True


def main() -> int:
    try:
        import tkinter as tk
        from tkinter import scrolledtext, messagebox

        root = tk.Tk()
        root.title("CliniView DICOM Web - Windows Installer")
        root.geometry("680x440")
        root.configure(bg="#0b1528")

        ico = get_app_dir() / "static" / "app_icon.ico"
        if ico.exists():
            try:
                root.iconbitmap(str(ico))
            except Exception:
                pass

        lbl = tk.Label(
            root,
            text="CliniView DICOM Web — Windows Setup Wizard",
            font=("Segoe UI", 14, "bold"),
            fg="#38bdf8",
            bg="#0b1528",
        )
        lbl.pack(pady=(14, 6))

        txt = scrolledtext.ScrolledText(root, height=16, bg="#0f172a", fg="#e2e8f0", font=("Consolas", 9))
        txt.pack(fill="both", expand=True, padx=16, pady=8)

        def log_fn(msg: str) -> None:
            txt.insert("end", msg + "\n")
            txt.see("end")
            root.update()

        def start_setup() -> None:
            btn_install.config(state="disabled")
            ok = run_install(log_fn)
            if ok:
                messagebox.showinfo("Setup Complete", "CliniView DICOM Web installed successfully!")
            else:
                messagebox.showerror("Setup Failed", "Check the log output for details.")
            btn_install.config(state="normal")

        btn_frame = tk.Frame(root, bg="#0b1528")
        btn_frame.pack(pady=10)
        btn_install = tk.Button(
            btn_frame,
            text="Install / Repair CliniView DICOM Web",
            command=start_setup,
            bg="#0284c7",
            fg="white",
            font=("Segoe UI", 10, "bold"),
            padx=16,
            pady=6,
        )
        btn_install.pack(side="left", padx=8)
        tk.Button(
            btn_frame,
            text="Close",
            command=root.destroy,
            bg="#334155",
            fg="white",
            font=("Segoe UI", 10),
            padx=16,
            pady=6,
        ).pack(side="left", padx=8)

        root.mainloop()
        return 0
    except Exception:
        ok = run_install(print)
        input("\nPress Enter to exit...")
        return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
