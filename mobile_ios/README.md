# GE LOGIQ Totus — iOS (Apple) Mobile App (Local Wi-Fi)

Native **iOS (Swift + SwiftUI)** app for connecting to the **GE LOGIQ Totus Web DICOM** server over your clinic's local Wi-Fi.

## Features
- Configurable Local Wi-Fi Server URL (e.g., `http://192.168.1.121:8080`)
- Encrypted Token Login (`/api/auth/login`)
- Searchable Ultrasound Studies Worklist
- Pinch-to-Zoom & Drag-to-Pan DICOM Image Viewer + Cine Loop Playback
- `Info.plist` includes `NSAllowsLocalNetworking` for direct local Wi-Fi `http://` access

## How to Build & Install on iPhone / iPad
1. On a Mac, open **Xcode → File → New → Project → iOS App (SwiftUI)**.
2. Copy the `Sources/` Swift files and `Info.plist` from `ge_logiq_mobile_ios/` into your Xcode target.
3. Connect your iPhone/iPad, select your team signing certificate, and click **Run (⌘R)**.
4. Connect your iPhone to the same clinic Wi-Fi as the Windows PC and sign in.
