"""Windows Uninstaller Wizard for CliniView DICOM Web."""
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


def run_uninstall(log_fn, delete_data: bool = False) -> bool:
    app_dir = get_app_dir()
    os.chdir(app_dir)
    log_fn("============================================================")
    log_fn("  CliniView DICOM Web - Windows Uninstaller")
    log_fn("============================================================")
    log_fn(f"Target folder: {app_dir}")

    # [1/4] Stop running server on port 8080 or CliniView_DICOM_Web.exe
    log_fn("[1/4] Stopping running CliniView server processes...")
    subprocess.run(["taskkill", "/F", "/IM", "CliniView_DICOM_Web.exe"], capture_output=True, check=False)
    subprocess.run(
        [
            "powershell",
            "-NoProfile",
            "-Command",
            "Get-NetTCPConnection -LocalPort 8080 -ErrorAction SilentlyContinue | ForEach-Object { Stop-Process -Id $_.OwningProcess -Force -ErrorAction SilentlyContinue }",
        ],
        capture_output=True,
        check=False,
    )
    log_fn("[OK] Stopped active server processes.")

    # [2/4] Remove Desktop & Start Menu shortcuts
    log_fn("[2/4] Removing Desktop & Start Menu shortcuts...")
    ps_shortcuts = (
        "$desktop = [Environment]::GetFolderPath('Desktop');"
        "$startMenu = [Environment]::GetFolderPath('Programs');"
        "foreach ($dir in @($desktop, $startMenu)) {"
        "  foreach ($name in @('CliniView DICOM Web.lnk', 'CliniView_DICOM_Web.lnk', 'GE LOGIQ Totus Web DICOM.lnk')) {"
        "    $p = Join-Path $dir $name;"
        "    if (Test-Path $p) { Remove-Item $p -Force -ErrorAction SilentlyContinue }"
        "  }"
        "}"
    )
    subprocess.run(["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command", ps_shortcuts], capture_output=True, check=False)
    log_fn("[OK] Shortcuts removed.")

    # [3/4] Remove Windows Firewall rules
    log_fn("[3/4] Removing Windows Firewall rules...")
    for name in (
        "CliniView Web UI 8080",
        "CliniView DICOM SCP 104",
        "GE LOGIQ Totus Web 8080",
        "GE LOGIQ Totus DICOM 104",
    ):
        subprocess.run(
            ["netsh", "advfirewall", "firewall", "delete", "rule", f"name={name}"],
            capture_output=True,
            check=False,
        )
    log_fn("[OK] Firewall rules cleaned up.")

    # [4/4] Remove .venv (and optionally data/)
    log_fn("[4/4] Removing Python virtual environment (.venv)...")
    venv_dir = app_dir / ".venv"
    if venv_dir.exists():
        shutil.rmtree(venv_dir, ignore_errors=True)
    log_fn("[OK] .venv removed.")

    if delete_data:
        data_dir = app_dir / "data"
        if data_dir.exists():
            shutil.rmtree(data_dir, ignore_errors=True)
            log_fn("[OK] Patient database & DICOM data (data/) deleted.")
    else:
        log_fn("[INFO] Patient data folder (data/) preserved for safety.")

    log_fn("============================================================")
    log_fn("  Uninstall Complete! You may now delete this folder if desired.")
    log_fn("============================================================")
    return True


def main() -> int:
    try:
        import tkinter as tk
        from tkinter import messagebox, scrolledtext

        root = tk.Tk()
        root.title("CliniView DICOM Web - Windows Uninstaller")
        root.geometry("660x440")
        root.configure(bg="#0b1528")

        ico = get_app_dir() / "static" / "app_icon.ico"
        if ico.exists():
            try:
                root.iconbitmap(str(ico))
            except Exception:
                pass

        tk.Label(
            root,
            text="CliniView DICOM Web — Windows Uninstaller",
            font=("Segoe UI", 14, "bold"),
            fg="#f87171",
            bg="#0b1528",
        ).pack(pady=(14, 6))

        var_del_data = tk.BooleanVar(value=False)
        tk.Checkbutton(
            root,
            text="Also delete patient databases & DICOM files (data/ folder)",
            variable=var_del_data,
            bg="#0b1528",
            fg="#e2e8f0",
            selectcolor="#0f172a",
            activebackground="#0b1528",
            activeforeground="#e2e8f0",
            font=("Segoe UI", 10),
        ).pack(pady=(0, 6))

        txt = scrolledtext.ScrolledText(root, height=15, bg="#0f172a", fg="#e2e8f0", font=("Consolas", 9))
        txt.pack(fill="both", expand=True, padx=16, pady=8)

        def log_fn(msg: str) -> None:
            txt.insert("end", msg + "\n")
            txt.see("end")
            root.update()

        def start_uninstall() -> None:
            if not messagebox.askyesno("Confirm Uninstall", "Uninstall CliniView DICOM Web shortcuts, firewall rules, and .venv?"):
                return
            btn_uninst.config(state="disabled")
            ok = run_uninstall(log_fn, delete_data=bool(var_del_data.get()))
            if ok:
                messagebox.showinfo("Uninstall Complete", "CliniView DICOM Web has been uninstalled.")
            btn_uninst.config(state="normal")

        btn_frame = tk.Frame(root, bg="#0b1528")
        btn_frame.pack(pady=10)
        btn_uninst = tk.Button(
            btn_frame,
            text="Uninstall CliniView DICOM Web",
            command=start_uninstall,
            bg="#dc2626",
            fg="white",
            font=("Segoe UI", 10, "bold"),
            padx=16,
            pady=6,
        )
        btn_uninst.pack(side="left", padx=8)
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
        ans = input("Also delete patient data/ folder? (y/N): ").strip().lower() == "y"
        run_uninstall(print, delete_data=ans)
        input("\nPress Enter to exit...")
        return 0


if __name__ == "__main__":
    raise SystemExit(main())
