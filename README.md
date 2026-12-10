# CliniView DICOM Web

A locally-installable Windows web application that acts as a **Universal DICOM Receiver (SCP)**, **DICOM Query/Retrieve Client (SCU)**, **Doctor DICOM Viewer & Editor**, **User Access Control & Audit System**, and **Odoo (v12–Latest) Read-Only Image Gateway** for **any DICOM-compatible Ultrasound, CR, DX, CT, or MR machine** (GE, Mindray, Samsung, Philips, Siemens, Canon, Fujifilm, etc.).

---

## Repository Structure

```text
cliniview_dicom/
├── app/
│   ├── main.py              # FastAPI server, auth, RBAC, Odoo gateway & WebSocket (/ws)
│   ├── auth.py              # PBKDF2-SHA256 password encryption, sessions, permissions & API keys
│   ├── dicom_engine.py      # pynetdicom SCP (C-ECHO/C-STORE) & SCU (C-ECHO/C-FIND/C-MOVE/C-GET)
│   ├── image_processor.py   # pydicom/Pillow/numpy rendering, CR/US windowing, DICOM & PDF export
│   ├── database.py          # SQLite (WAL) schema for studies, users, sessions & audit logs
│   └── config.py            # Environment & runtime configuration
├── static/
│   ├── index.html           # Login gatekeeper, Worklist, Viewer, Network, Logs & Admin Panel
│   ├── styles.css           # Dark clinical responsive theme
│   ├── app.js               # HTML5 Canvas DICOM viewer, measurements & Admin UI
│   └── odoo-viewer.html     # Dedicated Read-Only & Zoom-Only viewer for Odoo
├── odoo_connector/
│   ├── ge_logiq_gateway_client.py  # Universal Odoo 12–18+ Python connector client
│   └── README_ODOO.md              # Odoo integration instructions
├── CliniView_Installer.exe  # Windows Setup Wizard (.exe) with Desktop shortcut & firewall setup
├── CliniView_DICOM_Web.exe  # Windows Launcher (.exe) that starts the server & opens browser
├── install_windows.bat      # Batch fallback installer (UAC, Python, PATH, venv, firewall, shortcut)
├── start_server.bat         # Launcher (starts server & opens http://localhost:8080)
├── requirements.txt         # Python dependencies
├── .env.example             # Default environment configuration template
├── technical_document.docx  # Simplified guide for doctors, technicians, and developers
└── simple_steps.docx        # Quick step-by-step guide for USB import & direct machine transfer
```

---

## Local Windows Installation

1. Double-click `install_windows.bat` (automatically requests Administrator rights, installs Python 3.12 if missing, updates System `PATH`, creates `.venv`, installs dependencies, and opens Windows Firewall TCP ports `104` and `8080`).
2. Double-click the **CliniView DICOM Web** shortcut on your Desktop (or run `start_server.bat`).
3. Your browser opens `http://localhost:8080` automatically once the server is ready.
4. Sign in on the Login screen using your `admin` credentials (provided by your clinic owner / IT administrator) or an account created in the Admin Panel.

---

## Steps to Connect Any DICOM Machine (Ultrasound / CR / DX)

1. **Check This PC's LAN IP**
   - Sign in at `http://localhost:8080` and open the **Machine & Network** tab.
   - Note **This PC LAN IP(s)**, **Local AE Title**, and **Port** (`104`).
2. **Configure the Imaging Machine**
   - Ensure the imaging machine and the Windows PC are on the same local network (LAN).
   - On the machine's **Dicom** setup screen, add a new **Storage / Verify** destination:
     - **AE Title**: `<Your Local AE Title>` (e.g. `CLINIVIEW_SCP` or `LOGIQ_WEB_SCP`)
     - **IP Address**: `<Your Windows PC LAN IP>`
     - **Port**: `104`
   - Click **Verify** on the machine to confirm the connection.
3. **Configure Machine Details in the Web UI**
   - In **Machine & Network → Remote Modality / Scanner**, enter the machine's **AE Title**, **IP Address**, and **Port** (`104`).
   - Click **Save & Restart DICOM SCP**, then click **Test Connection (C-ECHO)**.
4. **Receive or Fetch Images**
   - **Push from Machine**: Send exams from your scanner; they appear live in **Worklist** with an incoming alert popup and `NEW` badge.
   - **Fetch from Machine**: Use **Query Machine (C-FIND)** and **Fetch Study (C-MOVE / C-GET)** in **Machine & Network**.
   - **Import Local Files**: Use **+ Import .DCM** in the top bar to load `.dcm` files from USB or disk.

---

## Key Features

- **Login, Branding & Guided Tour**: Clinical split-screen login gatekeeper, customizable Company Logo & Name (shown on Login & header), PBKDF2-SHA256 encrypted passwords, protected default `admin` account, per-screen & CRUD (`Read`, `Create`, `Write`, `Delete`) access rights, Login/Logout Activity Logger, and an interactive spotlight tutorial for new users (with per-user skip persistence and `? Tour` replay).
- **Viewer & Measurements**: Pan/Zoom, interactive Window/Level + Level/Window/Brightness/Contrast sliders + Auto W/L, multi-frame Cine Loop playback, Rotate/Flip/Invert, Doppler/Cyan/Sepia colormaps, and calibrated measurements (Line, Ellipse Area, 3-Point Angle, Arrow, Text).
- **Doctor Editing & Export**: Edit Patient Name, ID, DOB, Sex, Physicians, and Clinical Notes; export modified `.dcm` (with updated tags & burned-in annotations), `.png`, or **PDF Diagnostic Reports**.
- **Odoo API Connector Gateway (Odoo 12 to Latest)**: Generate API keys in the Admin Panel so any Odoo version can open patient images in a strictly **Read-Only + Zoom-Only** viewer (`/api/odoo/viewer`) without edit or delete permissions.
- **Tech Stack**: Python 3.10+, FastAPI, Uvicorn, `pynetdicom`, `pydicom`, `pylibjpeg`, Pillow, NumPy, ReportLab, SQLite, HTML5 Canvas.

---

## License & Proprietary Notice

**All Rights Reserved — Private Property**

This software, including its source code, documentation, and associated files, is the private and proprietary property of the author/owner.

- **No Modification**: You may not modify, adapt, reverse-engineer, or create derivative works from this software without prior explicit written permission from the owner.
- **No Resale or Redistribution**: You may not sell, resell, license, sublicense, distribute, or transfer this software (in whole or in part) to any third party without prior explicit written permission and proper acknowledgment of the owner.

Unauthorized use, modification, distribution, or resale is strictly prohibited.
