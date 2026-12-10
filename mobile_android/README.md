# GE LOGIQ Totus — Android Mobile App (Local Wi-Fi)

Native **Android (Kotlin + Jetpack Compose)** mobile app for connecting to the **GE LOGIQ Totus Web DICOM** server over your clinic's local Wi-Fi.

## Features
- Configurable Local Wi-Fi Server URL (e.g., `http://192.168.1.121:8080`)
- Encrypted Token Login (`/api/auth/login`)
- Searchable Ultrasound Studies Worklist
- Pinch-to-Zoom & Drag-to-Pan DICOM Image Viewer + Cine Loop Playback

## How to Build & Install on Android
1. Open this folder (`ge_logiq_mobile_android`) in **Android Studio** (Ladybug / Koala or newer).
2. Let Gradle sync and download dependencies.
3. Connect your Android phone via USB (with USB Debugging enabled) or click **Build → Build Bundle(s) / APK(s) → Build APK(s)**.
4. Install the `.apk` on your Android phone, connect to the same Wi-Fi as the Windows PC, and sign in.
