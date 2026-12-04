# GE LOGIQ Totus — Web DICOM Workstation

A locally-installable Windows web application that acts as a **DICOM Receiver (SCP)**, **DICOM Query/Retrieve Client (SCU)**, **Ultrasound Viewer**, and **Doctor Editor & PDF Report Generator** for the **GE LOGIQ Totus** ultrasound machine.

---

## Repository Structure

```text
ge_logiq_totus_dicom/
├── app/
│   ├── main.py              # FastAPI server, REST APIs, WebSocket (/ws) live updates
│   ├── dicom_engine.py      # pynetdicom SCP (C-ECHO/C-STORE) & SCU (C-ECHO/C-FIND/C-MOVE/C-GET)
│   ├── image_processor.py   # pydicom/Pillow/numpy rendering, colormaps, DICOM & PDF export
│   ├── database.py          # SQLite (WAL) schema for studies, series, instances, and logs
│   └── config.py            # Environment & runtime configuration
├── static/
│   ├── index.html           # Web UI layout
│   ├── styles.css           # Dark clinical theme
│   └── app.js               # HTML5 Canvas DICOM viewer, measurements & machine setup
├── install_windows.bat      # Automated Windows installer (UAC, Python, PATH, venv, firewall, shortcut)
├── start_server.bat         # Launcher (starts server & opens http://localhost:8080)
├── requirements.txt         # Python dependencies
├── .env.example             # Default environment configuration template
└── technical_document.docx  # Full user & technical manual for doctors and technicians
```

---

## Local Windows Installation

1. Double-click `install_windows.bat` (automatically requests Administrator rights, installs Python 3.12 if missing, updates System `PATH`, creates `.venv`, installs dependencies, and opens Windows Firewall TCP ports `104` and `8080`).
2. Double-click the **GE LOGIQ Totus Web DICOM** shortcut on your Desktop (or run `start_server.bat`).
3. Your browser opens `http://localhost:8080` automatically once the server is ready.

---

## Steps to Connect to the GE LOGIQ Totus Machine

1. **Check This PC's LAN IP**
   - Open `http://localhost:8080` and go to the **Machine & Network** tab.
   - Note **This PC LAN IP(s)** (for example, `192.168.1.121`), **Local AE Title** (`LOGIQ_WEB_SCP`), and **Port** (`104`).
2. **Configure the GE LOGIQ Totus Machine**
   - Ensure the GE LOGIQ Totus and the Windows PC are on the same LAN subnet (e.g. `192.168.1.x`, Subnet Mask `255.255.255.0`).
   - On the GE LOGIQ Totus, open the **Dicom** tab and add a new **Storage / Verify** destination:
     - **AE Title**: `LOGIQ_WEB_SCP`
     - **IP Address**: `<Your Windows PC LAN IP>`
     - **Port**: `104`
   - Click **Verify** on the GE machine — it should return `C-ECHO Success`.
3. **Configure Machine Details in the Web UI**
   - In the **Machine & Network** tab under **GE LOGIQ Totus Machine**, enter the machine's **AE Title** (e.g. `LOGIQ-000000`), **IP Address**, and **Port** (`104`).
   - Click **Save & Restart DICOM SCP**, then click **Test Connection (C-ECHO)** to confirm two-way communication.
4. **Receive or Fetch Images**
   - **Push from Machine**: Send exams/images from GE LOGIQ Totus to `LOGIQ_WEB_SCP`; they appear live in the **Worklist** tab.
   - **Fetch from Machine**: Use **Query Machine (C-FIND)** and **Fetch Study (C-MOVE / C-GET)** in the **Machine & Network** tab.
   - **Import Local Files**: Use **+ Import .DCM** in the top bar to load `.dcm` files from USB or disk.

---

## Key Features

- **Viewer & Measurements**: Pan/Zoom, interactive Window/Level, multi-frame Cine Loop playback, Rotate/Flip/Invert, Doppler/GE Cyan/Sepia colormaps, Brightness/Contrast, and calibrated measurements (Line, Ellipse Area, 3-Point Angle, Arrow, Text).
- **Doctor Editing & Export**: Edit Patient Name, ID, DOB, Sex, Physicians, and Clinical Notes; export modified `.dcm` (with updated tags & burned-in annotations), `.png`, or **PDF Diagnostic Reports**.
- **Tech Stack**: Python 3.10+, FastAPI, Uvicorn, `pynetdicom`, `pydicom`, `pylibjpeg`, Pillow, NumPy, ReportLab, SQLite, HTML5 Canvas.
