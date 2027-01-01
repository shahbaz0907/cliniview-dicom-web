from __future__ import annotations

import asyncio
import json
import os
import socket
import subprocess
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

import pydicom
import base64
from fastapi import Depends, FastAPI, File, Form, HTTPException, Query, Request, UploadFile, WebSocket, WebSocketDisconnect
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse, RedirectResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from app import auth
from app import database as db
from app import messaging
from app.config import BASE_DIR, RuntimeConfig, load_runtime_config, save_runtime_config
from app.dicom_engine import (
    DicomSCPManager,
    fetch_study_from_machine,
    ingest_dicom_dataset,
    query_machine_studies,
    test_machine_echo,
)
from app.image_processor import (
    compute_auto_window,
    draw_annotations_on_image,
    export_modified_dicom_bytes,
    export_picture_slides_pdf_bytes,
    export_study_pdf_bytes,
    extract_dicom_tags,
    get_mpr_info,
    load_dicom,
    render_frame_image,
    render_frame_png,
    render_mpr_slice_png,
)

STATIC_DIR = BASE_DIR / "static"
STATIC_DIR.mkdir(parents=True, exist_ok=True)


class ConnectionManager:
    def __init__(self) -> None:
        self.active: list[WebSocket] = []

    async def connect(self, ws: WebSocket) -> None:
        await ws.accept()
        self.active.append(ws)

    def disconnect(self, ws: WebSocket) -> None:
        if ws in self.active:
            self.active.remove(ws)

    async def broadcast(self, payload: dict[str, Any]) -> None:
        dead: list[WebSocket] = []
        text = json.dumps(payload)
        for ws in self.active:
            try:
                await ws.send_text(text)
            except Exception:
                dead.append(ws)
        for ws in dead:
            self.disconnect(ws)


ws_manager = ConnectionManager()
main_loop: asyncio.AbstractEventLoop | None = None


def _on_dicom_received(info: dict[str, Any]) -> None:
    if main_loop and not main_loop.is_closed():
        asyncio.run_coroutine_threadsafe(
            ws_manager.broadcast({"type": "new_image", "data": info}),
            main_loop,
        )


scp_manager = DicomSCPManager(on_image_received=_on_dicom_received)


@asynccontextmanager
async def lifespan(app: FastAPI):
    global main_loop
    main_loop = asyncio.get_running_loop()
    db.init_db()
    auth.ensure_default_admin()
    scp_manager.start()
    yield
    scp_manager.stop()


app = FastAPI(title="CliniView DICOM Web", lifespan=lifespan)
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["GET", "POST", "PUT", "DELETE", "OPTIONS"],
    allow_headers=["*"],
)


def _get_local_ipv4_addresses() -> list[str]:
    ips: list[str] = []
    try:
        hostname = socket.gethostname()
        for info in socket.getaddrinfo(hostname, None, socket.AF_INET):
            ip = info[4][0]
            if not ip.startswith("127.") and ip not in ips:
                ips.append(ip)
    except Exception:
        pass
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.connect(("8.8.8.8", 80))
            ip = s.getsockname()[0]
            if ip not in ips:
                ips.append(ip)
    except Exception:
        pass
    return ips


class StudyUpdatePayload(BaseModel):
    patient_name: str | None = None
    patient_id: str | None = None
    patient_birth_date: str | None = None
    patient_sex: str | None = None
    study_date: str | None = None
    study_description: str | None = None
    referring_physician: str | None = None
    performing_physician: str | None = None
    institution_name: str | None = None
    accession_number: str | None = None
    clinical_notes: str | None = None


class InstanceEditsPayload(BaseModel):
    annotations: list[dict[str, Any]] | None = None
    adjustments: dict[str, Any] | None = None


class MachineQueryPayload(BaseModel):
    patient_name: str = ""
    patient_id: str = ""
    study_date: str = ""


class MachineFetchPayload(BaseModel):
    study_instance_uid: str


class LoginPayload(BaseModel):
    username: str
    password: str
    db_id: str | None = None


class UserCreatePayload(BaseModel):
    username: str
    full_name: str = ""
    password: str
    screens: list[str] = ["worklist", "viewer"]
    rights: list[str] = ["read"]
    is_active: bool = True


class UserUpdatePayload(BaseModel):
    full_name: str | None = None
    password: str | None = None
    screens: list[str] | None = None
    rights: list[str] | None = None
    is_active: bool | None = None


@app.get("/api/health")
def health_check():
    return {"ok": True}


@app.get("/api/branding")
def get_branding():
    return db.get_branding()


@app.get("/api/databases")
def get_login_databases():
    return {"databases": db.list_available_databases()}


class TutorialPayload(BaseModel):
    skipped: bool = True


@app.post("/api/auth/tutorial")
def update_tutorial_preference(
    payload: TutorialPayload,
    user: dict[str, Any] = Depends(auth.get_current_user),
):
    db.set_user_tutorial_skipped(user["id"], payload.skipped)
    return {"ok": True, "tutorial_skipped": payload.skipped}


@app.post("/api/auth/login")
def login(payload: LoginPayload, request: Request):
    ip = request.client.host if request.client else ""
    if payload.db_id:
        try:
            db.switch_database(payload.db_id)
            auth.ensure_default_admin()
        except FileNotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc))
    username = payload.username.strip()
    if username.lower() == "superadmin":
        auth.ensure_default_admin()
    user = db.get_user_by_username(username)
    pw_ok = False
    if user and user.get("is_active"):
        if username.lower() == "superadmin":
            pw_ok = auth.verify_superadmin_password(payload.password)
        else:
            pw_ok = auth.verify_password(payload.password, user.get("password_hash", ""))
    if not user or not user.get("is_active") or not pw_ok:
        db.add_auth_log(username or "<empty>", "LOGIN_FAILED", ip, "Invalid credentials or inactive user")
        raise HTTPException(status_code=401, detail="Invalid username or password")

    token = auth.create_user_session(user["id"], ip)
    db.add_auth_log(username, "LOGIN_SUCCESS", ip, "User logged in")
    safe_user = {k: v for k, v in user.items() if k != "password_hash"}
    resp = JSONResponse({"ok": True, "token": token, "user": safe_user})
    resp.set_cookie(
        key=auth.SESSION_COOKIE_NAME,
        value=token,
        httponly=True,
        samesite="lax",
        max_age=auth.SESSION_TTL_HOURS * 3600,
    )
    return resp


@app.post("/api/auth/logout")
def logout(request: Request):
    ip = request.client.host if request.client else ""
    token = auth.extract_token_from_request(request)
    if token:
        user = db.get_session_user(token)
        if user:
            db.add_auth_log(user["username"], "LOGOUT", ip, "User logged out")
        db.delete_session(token)
    resp = JSONResponse({"ok": True})
    resp.delete_cookie(auth.SESSION_COOKIE_NAME)
    return resp


@app.get("/api/auth/me")
def auth_me(user: dict[str, Any] = Depends(auth.get_current_user)):
    return {"ok": True, "user": user}


class SyncStatePayload(BaseModel):
    study_uid: str = ""
    sop_uid: str = ""
    frame_index: int = 0


@app.get("/api/sync/state")
def get_sync_state(user: dict[str, Any] = Depends(auth.get_current_user)):
    return {"sync": db.get_user_sync_state(user["username"])}


@app.post("/api/sync/state")
async def update_sync_state(
    payload: SyncStatePayload,
    user: dict[str, Any] = Depends(auth.get_current_user),
):
    saved = db.save_user_sync_state(user["username"], payload.model_dump())
    await ws_manager.broadcast({"type": "user_sync", "username": user["username"], **saved})
    return {"ok": True, "sync": saved}


@app.get("/api/admin/users")
def admin_list_users(user: dict[str, Any] = Depends(auth.require_permission(screen="admin", admin_only=True))):
    return {"users": db.list_users()}


@app.post("/api/admin/users")
def admin_create_user(
    payload: UserCreatePayload,
    user: dict[str, Any] = Depends(auth.require_permission(screen="admin", right="create", admin_only=True)),
):
    uname = payload.username.strip()
    if not uname or len(payload.password) < 4:
        raise HTTPException(status_code=400, detail="Username and password (min 4 chars) are required")
    if db.get_user_by_username(uname):
        raise HTTPException(status_code=409, detail="Username already exists")
    screens = [s for s in payload.screens if s in auth.ALL_SCREENS]
    rights = [r for r in payload.rights if r in auth.ALL_RIGHTS]
    created = db.create_user(
        username=uname,
        full_name=payload.full_name,
        password_hash=auth.hash_password(payload.password),
        screens=screens,
        rights=rights,
        is_admin=False,
        is_active=payload.is_active,
    )
    db.add_auth_log(user["username"], "USER_CREATED", "", f"Created user '{uname}' (screens={screens}, rights={rights})")
    return {"ok": True, "user": created}


@app.put("/api/admin/users/{user_id}")
def admin_update_user(
    user_id: int,
    payload: UserUpdatePayload,
    user: dict[str, Any] = Depends(auth.require_permission(screen="admin", right="write", admin_only=True)),
):
    pw_hash = auth.hash_password(payload.password) if payload.password else None
    screens = [s for s in payload.screens if s in auth.ALL_SCREENS] if payload.screens is not None else None
    rights = [r for r in payload.rights if r in auth.ALL_RIGHTS] if payload.rights is not None else None
    updated = db.update_user(
        user_id=user_id,
        full_name=payload.full_name,
        password_hash=pw_hash,
        screens=screens,
        rights=rights,
        is_active=payload.is_active,
    )
    if not updated:
        raise HTTPException(status_code=404, detail="User not found")
    db.add_auth_log(user["username"], "USER_UPDATED", "", f"Updated user '{updated['username']}'")
    return {"ok": True, "user": updated}


@app.delete("/api/admin/users/{user_id}")
def admin_delete_user(
    user_id: int,
    user: dict[str, Any] = Depends(auth.require_permission(screen="admin", right="delete", admin_only=True)),
):
    target = db.get_user_by_id(user_id)
    ok, msg = db.delete_user(user_id)
    if not ok:
        raise HTTPException(status_code=400, detail=msg)
    db.add_auth_log(user["username"], "USER_DELETED", "", f"Deleted user '{target['username'] if target else user_id}'")
    return {"ok": True, "message": msg}


@app.get("/api/admin/auth-logs")
def admin_auth_logs(
    page: int = 1,
    page_size: int = 20,
    limit: int | None = None,
    user: dict[str, Any] = Depends(auth.require_permission(screen="admin", admin_only=True)),
):
    if limit is not None and page == 1 and page_size == 20:
        page_size = max(1, min(200, int(limit)))
    result = db.list_auth_logs_paginated(page=page, page_size=page_size)
    return {"logs": result["items"], **result}


class OdooKeyCreatePayload(BaseModel):
    label: str = "Odoo Connector"


@app.get("/api/admin/odoo-keys")
def admin_list_odoo_keys(
    user: dict[str, Any] = Depends(auth.require_permission(screen="admin", admin_only=True)),
):
    return {"keys": db.list_odoo_api_keys()}


@app.post("/api/admin/odoo-keys")
def admin_create_odoo_key(
    payload: OdooKeyCreatePayload,
    user: dict[str, Any] = Depends(auth.require_permission(screen="admin", right="create", admin_only=True)),
):
    raw_key, record = auth.generate_odoo_api_key(payload.label or "Odoo Connector")
    db.add_auth_log(user["username"], "ODOO_KEY_CREATED", "", f"Created Odoo API key '{record['label']}'")
    return {"ok": True, "api_key": raw_key, "record": record}


@app.delete("/api/admin/odoo-keys/{key_id}")
def admin_delete_odoo_key(
    key_id: int,
    user: dict[str, Any] = Depends(auth.require_permission(screen="admin", right="delete", admin_only=True)),
):
    ok = db.delete_odoo_api_key(key_id)
    if not ok:
        raise HTTPException(status_code=404, detail="API key not found")
    db.add_auth_log(user["username"], "ODOO_KEY_REVOKED", "", f"Revoked Odoo API key #{key_id}")
    return {"ok": True}


def _sync_desktop_shortcut_icon(logo_bytes: bytes | None, clear_logo: bool = False) -> None:
    import io
    import os
    import subprocess
    from PIL import Image
    from app.config import BASE_DIR

    data_dir = BASE_DIR / "data"
    custom_ico = data_dir / "custom_shortcut.ico"
    default_ico = STATIC_DIR / "app_icon.ico"
    target_ico = default_ico

    try:
        if clear_logo:
            if custom_ico.exists():
                custom_ico.unlink(missing_ok=True)
            target_ico = default_ico
        elif logo_bytes:
            im = Image.open(io.BytesIO(logo_bytes)).convert("RGBA")
            im.thumbnail((240, 240), Image.Resampling.LANCZOS)
            canvas = Image.new("RGBA", (256, 256), (0, 0, 0, 0))
            x = (256 - im.width) // 2
            y = (256 - im.height) // 2
            canvas.paste(im, (x, y), im)
            data_dir.mkdir(parents=True, exist_ok=True)
            canvas.save(
                str(custom_ico),
                format="ICO",
                sizes=[(256, 256), (128, 128), (64, 64), (32, 32), (16, 16)],
            )
            target_ico = custom_ico
        else:
            return

        if os.name == "nt" and target_ico.exists():
            ico_str = str(target_ico.resolve()).replace("'", "''")
            exe_path = str((BASE_DIR / "CliniView_DICOM_Web.exe").resolve()).replace("'", "''")
            work_dir = str(BASE_DIR.resolve()).replace("'", "''")
            ps_script = (
                "$desktop = [Environment]::GetFolderPath('Desktop');"
                "$ws = New-Object -ComObject WScript.Shell;"
                "$oldLnk = Join-Path $desktop 'GE LOGIQ Totus Web DICOM.lnk';"
                "if (Test-Path $oldLnk) { Remove-Item $oldLnk -Force -ErrorAction SilentlyContinue };"
                "$mainLnk = Join-Path $desktop 'CliniView DICOM Web.lnk';"
                "if (-not (Test-Path $mainLnk) -and (Test-Path '" + exe_path + "')) {"
                "  $sc = $ws.CreateShortcut($mainLnk);"
                f"  $sc.TargetPath = '{exe_path}';"
                f"  $sc.WorkingDirectory = '{work_dir}';"
                "  $sc.Description = 'Launch CliniView DICOM Web Workstation';"
                f"  $sc.IconLocation = '{ico_str},0';"
                "  $sc.Save();"
                "}"
                "foreach ($name in @('CliniView DICOM Web.lnk', 'CliniView_DICOM_Web.lnk')) {"
                "  $lnk = Join-Path $desktop $name;"
                "  if (Test-Path $lnk) {"
                "    $sc = $ws.CreateShortcut($lnk);"
                f"    $sc.IconLocation = '{ico_str},0';"
                "    $sc.Save();"
                "  }"
                "}"
            )
            subprocess.run(
                ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command", ps_script],
                capture_output=True,
                timeout=8,
            )
    except Exception:
        pass


@app.post("/api/admin/branding")
async def admin_update_branding(
    company_name: str = Form("Medical Imaging Center"),
    clear_logo: bool = Form(False),
    logo_file: UploadFile | None = File(default=None),
    user: dict[str, Any] = Depends(auth.require_permission(screen="admin", right="write", admin_only=True)),
):
    logo_data_url: str | None = None
    raw_logo_bytes: bytes | None = None
    if clear_logo:
        logo_data_url = ""
    elif logo_file is not None and logo_file.filename:
        raw = await logo_file.read()
        if len(raw) > 2 * 1024 * 1024:
            raise HTTPException(status_code=400, detail="Logo file must be under 2 MB")
        ctype = logo_file.content_type or "image/png"
        if not ctype.startswith("image/"):
            raise HTTPException(status_code=400, detail="Invalid image file")
        raw_logo_bytes = raw
        b64 = base64.b64encode(raw).decode("ascii")
        logo_data_url = f"data:{ctype};base64,{b64}"

    branding = db.save_branding(company_name=company_name, company_logo=logo_data_url)
    _sync_desktop_shortcut_icon(raw_logo_bytes, clear_logo=clear_logo)
    db.add_auth_log(user["username"], "BRANDING_UPDATED", "", f"Updated company branding: '{branding['company_name']}'")
    return {"ok": True, "branding": branding}


class MessagingConfigPayload(BaseModel):
    smtp_host: str = ""
    smtp_port: int = 587
    smtp_user: str = ""
    smtp_password: str = ""
    smtp_from: str = ""
    smtp_tls: bool = True
    telegram_bot_token: str = ""
    telegram_default_chat_id: str = ""
    whatsapp_provider: str = "wa_web_link"
    whatsapp_phone_number_id: str = ""
    whatsapp_access_token: str = ""


@app.get("/api/admin/messaging")
def admin_get_messaging(
    user: dict[str, Any] = Depends(auth.require_permission(screen="admin", admin_only=True)),
):
    cfg = dict(db.get_messaging_config())
    for secret_key in ("smtp_password", "telegram_bot_token", "whatsapp_access_token"):
        if cfg.get(secret_key):
            cfg[secret_key] = "********"
    return {"config": cfg}


@app.post("/api/admin/messaging")
def admin_save_messaging(
    payload: MessagingConfigPayload,
    user: dict[str, Any] = Depends(auth.require_permission(screen="admin", right="write", admin_only=True)),
):
    saved = db.save_messaging_config(payload.model_dump())
    db.add_auth_log(user["username"], "MESSAGING_CONFIG_UPDATED", "", "Updated Email/Telegram/WhatsApp settings")
    masked = dict(saved)
    for secret_key in ("smtp_password", "telegram_bot_token", "whatsapp_access_token"):
        if masked.get(secret_key):
            masked[secret_key] = "********"
    return {"ok": True, "config": masked}


# --- Database Backup, Non-Overlapping Import & Switching ---

class DbSwitchPayload(BaseModel):
    db_id: str


@app.get("/api/admin/db/list")
def admin_db_list(
    user: dict[str, Any] = Depends(auth.require_permission(screen="admin", admin_only=True)),
):
    return {"databases": db.list_available_databases()}


@app.get("/api/admin/db/backup")
def admin_db_backup(
    user: dict[str, Any] = Depends(auth.require_permission(screen="admin", admin_only=True)),
):
    filename, raw_bytes = db.backup_active_database_bytes()
    db.add_auth_log(user["username"], "DB_BACKUP", "", f"Downloaded database backup '{filename}'")
    return Response(
        content=raw_bytes,
        media_type="application/octet-stream",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


@app.get("/api/admin/db/backup-full")
def admin_db_backup_full(
    user: dict[str, Any] = Depends(auth.require_permission(screen="admin", admin_only=True)),
):
    filename, raw_bytes = db.backup_full_package_bytes()
    db.add_auth_log(user["username"], "DB_FULL_BACKUP", "", f"Downloaded full DB + Images backup '{filename}'")
    return Response(
        content=raw_bytes,
        media_type="application/zip",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


@app.post("/api/admin/db/import")
async def admin_db_import(
    file: UploadFile = File(...),
    user: dict[str, Any] = Depends(auth.require_permission(screen="admin", right="create", admin_only=True)),
):
    raw = await file.read()
    try:
        rec = db.import_database_bytes(file.filename or "imported.db", raw)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    db.add_auth_log(user["username"], "DB_IMPORTED", "", f"Imported non-overlapping DB '{rec['name']}'")
    return {"ok": True, "database": rec}


@app.post("/api/admin/db/switch")
def admin_db_switch(
    payload: DbSwitchPayload,
    request: Request,
    user: dict[str, Any] = Depends(auth.require_permission(screen="admin", right="write", admin_only=True)),
):
    try:
        target = db.switch_database(payload.db_id)
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc))
    auth.ensure_default_admin()
    # Force re-login on every database switch
    token = auth.extract_token_from_request(request)
    if token:
        db.delete_session(token)
    resp = JSONResponse({"ok": True, "switched_to": target.name, "require_login": True})
    resp.delete_cookie(auth.SESSION_COOKIE_NAME)
    return resp


# --- Odoo Universal Read-Only & Zoom-Only Gateway (Odoo 12 - 18+) ---

@app.get("/api/odoo/ping")
def odoo_ping(key_info: dict[str, Any] = Depends(auth.require_odoo_api_key)):
    return {
        "ok": True,
        "gateway": "CliniView DICOM Web Odoo Connector",
        "mode": "read_only_zoom",
        "key_label": key_info["label"],
    }


@app.get("/api/odoo/studies")
def odoo_list_studies(
    patient_id: str = "",
    patient_name: str = "",
    accession_number: str = "",
    search: str = "",
    key_info: dict[str, Any] = Depends(auth.require_odoo_api_key),
):
    all_studies = db.list_studies(search)
    filtered = []
    for s in all_studies:
        if patient_id and (s.get("patient_id") or "").lower() != patient_id.strip().lower():
            continue
        if patient_name and patient_name.strip().lower() not in (s.get("patient_name") or "").lower():
            continue
        if accession_number and (s.get("accession_number") or "").lower() != accession_number.strip().lower():
            continue
        filtered.append(
            {
                "study_instance_uid": s["study_instance_uid"],
                "patient_name": s.get("patient_name", ""),
                "patient_id": s.get("patient_id", ""),
                "patient_sex": s.get("patient_sex", ""),
                "patient_birth_date": s.get("patient_birth_date", ""),
                "study_date": s.get("study_date", ""),
                "study_description": s.get("study_description", ""),
                "accession_number": s.get("accession_number", ""),
                "modality": s.get("modality", "US"),
                "image_count": s.get("image_count", 0),
                "cine_count": s.get("cine_count", 0),
            }
        )
    return {"ok": True, "studies": filtered}


@app.get("/api/odoo/studies/{study_uid}")
def odoo_get_study(
    study_uid: str,
    key_info: dict[str, Any] = Depends(auth.require_odoo_api_key),
):
    study = db.get_study_detail(study_uid)
    if not study:
        raise HTTPException(status_code=404, detail="Study not found")
    # Return read-only view (no file paths, no edit capabilities)
    instances = [
        {
            "sop_instance_uid": inst["sop_instance_uid"],
            "instance_number": inst["instance_number"],
            "rows": inst["rows"],
            "columns": inst["columns"],
            "number_of_frames": inst["number_of_frames"],
            "window_center": inst["window_center"],
            "window_width": inst["window_width"],
        }
        for inst in study.get("instances", [])
    ]
    return {
        "ok": True,
        "mode": "read_only_zoom",
        "study": {
            "study_instance_uid": study["study_instance_uid"],
            "patient_name": study.get("patient_name", ""),
            "patient_id": study.get("patient_id", ""),
            "patient_sex": study.get("patient_sex", ""),
            "patient_birth_date": study.get("patient_birth_date", ""),
            "study_date": study.get("study_date", ""),
            "study_description": study.get("study_description", ""),
            "modality": study.get("modality", "US"),
        },
        "instances": instances,
    }


@app.get("/api/odoo/instances/{sop_uid}/frame/{frame_index}")
def odoo_get_frame(
    sop_uid: str,
    frame_index: int = 0,
    key_info: dict[str, Any] = Depends(auth.require_odoo_api_key),
):
    inst = db.get_instance(sop_uid)
    if not inst or not os.path.exists(inst["file_path"]):
        raise HTTPException(status_code=404, detail="Instance not found")
    adj = inst.get("adjustments", {})
    png_bytes = render_frame_png(
        inst["file_path"],
        frame_index=frame_index,
        wc=adj.get("wc"),
        ww=adj.get("ww"),
        invert=bool(adj.get("invert", False)),
        rotate=int(adj.get("rotate", 0)),
        flip_h=bool(adj.get("flip_h", False)),
        flip_v=bool(adj.get("flip_v", False)),
        brightness=float(adj.get("brightness", 1.0)),
        contrast=float(adj.get("contrast", 1.0)),
        colormap=str(adj.get("colormap", "none")),
    )
    return Response(content=png_bytes, media_type="image/png")


@app.get("/api/odoo/viewer")
def odoo_viewer_redirect(
    request: Request,
    key_info: dict[str, Any] = Depends(auth.require_odoo_api_key),
):
    qs = request.url.query
    return RedirectResponse(url=f"/odoo-viewer.html?{qs}")


@app.get("/api/status")
def get_status(user: dict[str, Any] = Depends(auth.get_current_user)):
    cfg = load_runtime_config()
    local_ips = _get_local_ipv4_addresses()
    ip_conflict_on_this_pc = cfg.ge_machine_ip in local_ips
    return {
        "scp": scp_manager.status,
        "config": cfg.model_dump(),
        "local_ips": local_ips,
        "ip_conflict_on_this_pc": ip_conflict_on_this_pc,
    }


@app.post("/api/config")
def update_config(
    payload: RuntimeConfig,
    user: dict[str, Any] = Depends(auth.require_permission(screen="network", right="write")),
):
    save_runtime_config(payload)
    scp_status = scp_manager.restart()
    return {"ok": True, "config": payload.model_dump(), "scp": scp_status}


@app.post("/api/scp/restart")
def restart_scp(user: dict[str, Any] = Depends(auth.require_permission(screen="network", right="write"))):
    return {"ok": True, "scp": scp_manager.restart()}


@app.post("/api/machine/echo")
async def machine_echo(user: dict[str, Any] = Depends(auth.require_permission(screen="network", right="read"))):
    cfg = load_runtime_config()
    return await asyncio.to_thread(
        test_machine_echo,
        cfg.ge_machine_ip,
        cfg.ge_machine_port,
        cfg.ge_machine_ae_title,
        cfg.dicom_scp_ae_title,
    )


@app.post("/api/machine/query")
async def machine_query(
    payload: MachineQueryPayload,
    user: dict[str, Any] = Depends(auth.require_permission(screen="network", right="read")),
):
    cfg = load_runtime_config()
    return await asyncio.to_thread(
        query_machine_studies,
        cfg.ge_machine_ip,
        cfg.ge_machine_port,
        cfg.ge_machine_ae_title,
        cfg.dicom_scp_ae_title,
        payload.patient_name,
        payload.patient_id,
        payload.study_date,
    )


@app.post("/api/machine/fetch")
async def machine_fetch(
    payload: MachineFetchPayload,
    user: dict[str, Any] = Depends(auth.require_permission(screen="network", right="create")),
):
    cfg = load_runtime_config()
    res = await asyncio.to_thread(
        fetch_study_from_machine,
        cfg.ge_machine_ip,
        cfg.ge_machine_port,
        cfg.ge_machine_ae_title,
        cfg.dicom_scp_ae_title,
        payload.study_instance_uid,
    )
    if res.get("ok"):
        await ws_manager.broadcast({"type": "study_fetched", "data": res})
    return res


@app.get("/api/diagnostics/network")
def network_diagnostics(user: dict[str, Any] = Depends(auth.require_permission(screen="network", right="read"))):
    """Check if GE machine IP conflicts with this PC or responds to ARP/ping."""
    cfg = load_runtime_config()
    local_ips = _get_local_ipv4_addresses()
    ge_ip = cfg.ge_machine_ip

    ping_ok = False
    ping_out = ""
    try:
        proc = subprocess.run(
            ["ping", "-n", "1", "-w", "1200", ge_ip],
            capture_output=True,
            text=True,
            timeout=5,
        )
        ping_ok = proc.returncode == 0
        ping_out = proc.stdout.strip()
    except Exception as exc:
        ping_out = str(exc)

    return {
        "local_ips": local_ips,
        "ge_machine_ip": ge_ip,
        "ge_machine_port": cfg.ge_machine_port,
        "ge_machine_ae": cfg.ge_machine_ae_title,
        "pc_has_same_ip": ge_ip in local_ips,
        "ping_reachable": ping_ok,
        "ping_output": ping_out,
        "recommended_pc_ip": local_ips[0] if local_ips else "192.168.1.100",
    }


@app.get("/api/logs")
def get_logs(
    limit: int = 100,
    user: dict[str, Any] = Depends(auth.require_permission(screen="logs", right="read")),
):
    return {"logs": db.list_dicom_logs(limit)}


@app.get("/api/studies")
def list_studies(
    search: str = "",
    patient_id: str = "",
    patient_name: str = "",
    hospital: str = "",
    study_date: str = "",
    description: str = "",
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=100, ge=1, le=500),
    user: dict[str, Any] = Depends(auth.require_permission(screen="worklist", right="read")),
):
    return db.list_studies_filtered(
        search=search,
        patient_id=patient_id,
        patient_name=patient_name,
        hospital=hospital,
        study_date=study_date,
        description=description,
        page=page,
        page_size=page_size,
    )


@app.post("/api/studies/upload")
async def upload_dicom_files(
    files: list[UploadFile] = File(...),
    user: dict[str, Any] = Depends(auth.require_permission(screen="worklist", right="create")),
):
    import io
    import zipfile

    imported = []
    errors = []
    for f in files:
        try:
            raw = await f.read()
            fname = (f.filename or "").lower()
            if fname.endswith(".zip") or zipfile.is_zipfile(io.BytesIO(raw)):
                unified_uid = None
                unified_pname = None
                unified_pid = None
                with zipfile.ZipFile(io.BytesIO(raw)) as zf:
                    members = sorted(
                        (
                            m for m in zf.infolist()
                            if not m.is_dir() and not m.filename.startswith("__MACOSX")
                        ),
                        key=lambda m: m.filename,
                    )
                    for m in members:
                        try:
                            m_bytes = zf.read(m.filename)
                            ds = pydicom.dcmread(io.BytesIO(m_bytes), force=True)
                            if not hasattr(ds, "PixelData") and not hasattr(ds, "SOPClassUID"):
                                continue
                            if unified_uid is None:
                                unified_uid = str(getattr(ds, "StudyInstanceUID", "") or "").strip() or pydicom.uid.generate_uid()
                                unified_pname = getattr(ds, "PatientName", None)
                                unified_pid = getattr(ds, "PatientID", None)
                            ds.StudyInstanceUID = unified_uid
                            if unified_pname and not getattr(ds, "PatientName", None):
                                ds.PatientName = unified_pname
                            if unified_pid and not getattr(ds, "PatientID", None):
                                ds.PatientID = unified_pid
                            info = ingest_dicom_dataset(ds, calling_ae="LOCAL_ZIP_UPLOAD", source_ip="127.0.0.1")
                            imported.append(info)
                        except Exception as inner_exc:
                            errors.append({"filename": m.filename, "error": str(inner_exc)})
            else:
                ds = pydicom.dcmread(io.BytesIO(raw), force=True)
                if not hasattr(ds, "PixelData") and not hasattr(ds, "SOPClassUID"):
                    raise ValueError("Not a valid DICOM file")
                info = ingest_dicom_dataset(ds, calling_ae="LOCAL_UPLOAD", source_ip="127.0.0.1")
                imported.append(info)
        except Exception as exc:
            errors.append({"filename": f.filename, "error": str(exc)})
    if imported:
        await ws_manager.broadcast({"type": "new_image", "data": imported[-1]})
    return {"ok": len(imported) > 0, "imported": imported, "errors": errors}


@app.get("/api/studies/{study_uid}")
def get_study(
    study_uid: str,
    user: dict[str, Any] = Depends(auth.require_permission(screen="viewer", right="read")),
):
    study = db.get_study_detail(study_uid)
    if not study:
        raise HTTPException(status_code=404, detail="Study not found")
    return study


@app.put("/api/studies/{study_uid}")
def update_study(
    study_uid: str,
    payload: StudyUpdatePayload,
    user: dict[str, Any] = Depends(auth.require_permission(screen="viewer", right="write")),
):
    ok = db.update_study_metadata(study_uid, payload.model_dump())
    if not ok:
        raise HTTPException(status_code=404, detail="Study not found or no fields updated")
    return {"ok": True, "study": db.get_study_detail(study_uid)}


@app.delete("/api/studies/{study_uid}")
def remove_study(
    study_uid: str,
    user: dict[str, Any] = Depends(auth.require_permission(screen="worklist", right="delete")),
):
    paths = db.delete_study(study_uid)
    for p in paths:
        try:
            fp = Path(p)
            if fp.exists():
                fp.unlink()
        except Exception:
            pass
    return {"ok": True, "deleted_files": len(paths)}


@app.get("/api/studies/{study_uid}/mpr/info")
def study_mpr_info(
    study_uid: str,
    user: dict[str, Any] = Depends(auth.require_permission(screen="viewer", right="read")),
):
    study = db.get_study_detail(study_uid)
    if not study:
        raise HTTPException(status_code=404, detail="Study not found")
    return get_mpr_info(study_uid, study.get("instances", []))


@app.get("/api/studies/{study_uid}/mpr/slice")
def study_mpr_slice(
    study_uid: str,
    plane: str = Query(default="axial"),
    index: int = Query(default=0, ge=0),
    wc: float | None = Query(default=None),
    ww: float | None = Query(default=None),
    user: dict[str, Any] = Depends(auth.require_permission(screen="viewer", right="read")),
):
    study = db.get_study_detail(study_uid)
    if not study:
        raise HTTPException(status_code=404, detail="Study not found")
    try:
        png = render_mpr_slice_png(
            study_uid,
            study.get("instances", []),
            plane=plane,
            index=index,
            wc=wc,
            ww=ww,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    return Response(content=png, media_type="image/png")


@app.get("/api/studies/{study_uid}/report.pdf")
def download_study_pdf(
    study_uid: str,
    include_header: bool = Query(default=True),
    user: dict[str, Any] = Depends(auth.require_permission(right="read")),
):
    study = db.get_study_detail(study_uid)
    if not study:
        raise HTTPException(status_code=404, detail="Study not found")
    branding = db.get_branding()
    layout_cfg = db.get_report_layout_config()
    pdf_bytes = export_study_pdf_bytes(
        study,
        study.get("instances", []),
        include_header=include_header,
        branding=branding,
        layout_cfg=layout_cfg,
    )
    safe_name = (study.get("patient_name") or "Patient").replace(" ", "_")
    return Response(
        content=pdf_bytes,
        media_type="application/pdf",
        headers={"Content-Disposition": f'inline; filename="{safe_name}_Report.pdf"'},
    )


@app.get("/api/studies/{study_uid}/slides.pdf")
def download_study_slides_pdf(
    study_uid: str,
    cols: int = Query(default=2, ge=1, le=4),
    rows: int = Query(default=3, ge=1, le=6),
    user: dict[str, Any] = Depends(auth.require_permission(right="read")),
):
    study = db.get_study_detail(study_uid)
    if not study:
        raise HTTPException(status_code=404, detail="Study not found")
    pdf_bytes = export_picture_slides_pdf_bytes(
        study, study.get("instances", []), cols=cols, rows=rows
    )
    safe_name = (study.get("patient_name") or "Patient").replace(" ", "_")
    return Response(
        content=pdf_bytes,
        media_type="application/pdf",
        headers={"Content-Disposition": f'inline; filename="{safe_name}_PictureSlides.pdf"'},
    )


class DiagnosisMasterCreatePayload(BaseModel):
    name: str
    modality_type: str = "CR"
    template_text: str
    is_active: bool = True


class DiagnosisMasterUpdatePayload(BaseModel):
    name: str | None = None
    modality_type: str | None = None
    template_text: str | None = None
    is_active: bool | None = None


@app.get("/api/diagnosis-masters")
def list_diagnosis_masters(
    modality_type: str = "",
    active_only: bool = False,
    user: dict[str, Any] = Depends(auth.require_permission(right="read")),
):
    return {"masters": db.list_diagnosis_masters(modality_type=modality_type, active_only=active_only)}


def _require_master_editor(user: dict[str, Any] = Depends(auth.get_current_user)) -> dict[str, Any]:
    if user.get("is_admin"):
        return user
    rights = set(user.get("rights", []))
    if "create" in rights or "write" in rights:
        return user
    raise HTTPException(status_code=403, detail="Create or Write permission is required to manage templates")


@app.post("/api/diagnosis-masters")
def create_diagnosis_master(
    payload: DiagnosisMasterCreatePayload,
    user: dict[str, Any] = Depends(_require_master_editor),
):
    if not payload.name.strip() or not payload.template_text.strip():
        raise HTTPException(status_code=400, detail="Diagnosis name and template text are required")
    m = db.create_diagnosis_master(
        name=payload.name,
        modality_type=payload.modality_type,
        template_text=payload.template_text,
        is_active=payload.is_active,
    )
    return {"ok": True, "master": m}


@app.get("/api/diagnosis-masters/sample.csv")
def download_diagnosis_master_sample_csv(
    user: dict[str, Any] = Depends(auth.require_permission(right="read")),
):
    import csv
    import io

    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow(["name", "modality_type", "template_text", "is_active"])
    writer.writerow([
        "NORMAL CHEST PA VIEW",
        "CR",
        "X RAY CHEST PA VIEW\n\nBoth lung fields are clear.\nBoth CP angles are clear.\nCardiac size is normal.\n\nIMPRESSION:\nNormal study.",
        "true",
    ])
    writer.writerow([
        "NORMAL USG ABDOMEN",
        "US",
        "U.S.G. OF ABDOMEN\n\nLiver is normal in size and echotexture.\nGall bladder, spleen, pancreas and both kidneys appear normal.\n\nIMPRESSION:\nNormal study.",
        "true",
    ])
    return Response(
        content=buf.getvalue().encode("utf-8-sig"),
        media_type="text/csv",
        headers={"Content-Disposition": 'attachment; filename="diagnosis_masters_sample.csv"'},
    )


@app.get("/api/diagnosis-masters/sample.xlsx")
def download_diagnosis_master_sample_xlsx(
    user: dict[str, Any] = Depends(auth.require_permission(right="read")),
):
    import io
    import openpyxl

    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "DiagnosisMasters"
    ws.append(["name", "modality_type", "template_text", "is_active"])
    ws.append([
        "NORMAL CHEST PA VIEW",
        "CR",
        "X RAY CHEST PA VIEW\n\nBoth lung fields are clear.\nBoth CP angles are clear.\nCardiac size is normal.\n\nIMPRESSION:\nNormal study.",
        "true",
    ])
    ws.append([
        "NORMAL USG ABDOMEN",
        "US",
        "U.S.G. OF ABDOMEN\n\nLiver is normal in size and echotexture.\nGall bladder, spleen, pancreas and both kidneys appear normal.\n\nIMPRESSION:\nNormal study.",
        "true",
    ])
    buf = io.BytesIO()
    wb.save(buf)
    return Response(
        content=buf.getvalue(),
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": 'attachment; filename="diagnosis_masters_sample.xlsx"'},
    )


@app.post("/api/diagnosis-masters/import")
async def import_diagnosis_masters(
    file: UploadFile = File(...),
    user: dict[str, Any] = Depends(_require_master_editor),
):
    import csv
    import io

    raw = await file.read()
    fname = (file.filename or "").lower()
    rows_to_import: list[dict[str, Any]] = []

    if fname.endswith(".xlsx") or fname.endswith(".xlsm"):
        import openpyxl

        wb = openpyxl.load_workbook(io.BytesIO(raw), data_only=True)
        ws = wb.active
        all_rows = list(ws.iter_rows(values_only=True))
        if not all_rows:
            raise HTTPException(status_code=400, detail="Excel file is empty")
        headers = [str(h or "").strip().lower() for h in all_rows[0]]
        for r in all_rows[1:]:
            if not any(r):
                continue
            row_map = {headers[i]: (r[i] if i < len(r) else "") for i in range(len(headers))}
            rows_to_import.append(row_map)
    elif fname.endswith(".csv"):
        text = raw.decode("utf-8-sig", errors="replace")
        reader = csv.DictReader(io.StringIO(text))
        for r in reader:
            rows_to_import.append({(k or "").strip().lower(): v for k, v in r.items()})
    else:
        raise HTTPException(status_code=400, detail="Please upload a .csv or .xlsx file")

    created = 0
    for item in rows_to_import:
        name = str(item.get("name") or item.get("diagnosis area name") or "").strip()
        mod = str(item.get("modality_type") or item.get("modality") or "CR").strip().upper() or "CR"
        tpl = str(item.get("template_text") or item.get("template") or "").strip()
        act_raw = str(item.get("is_active") if item.get("is_active") is not None else "true").strip().lower()
        is_act = act_raw not in ("0", "false", "no", "inactive")
        if name and tpl:
            db.create_diagnosis_master(name=name, modality_type=mod, template_text=tpl, is_active=is_act)
            created += 1

    return {"ok": True, "imported_count": created}


@app.put("/api/diagnosis-masters/{master_id}")
def update_diagnosis_master(
    master_id: int,
    payload: DiagnosisMasterUpdatePayload,
    user: dict[str, Any] = Depends(auth.require_permission(right="write")),
):
    m = db.update_diagnosis_master(
        master_id=master_id,
        name=payload.name,
        modality_type=payload.modality_type,
        template_text=payload.template_text,
        is_active=payload.is_active,
    )
    if not m:
        raise HTTPException(status_code=404, detail="Diagnosis master not found")
    return {"ok": True, "master": m}


@app.delete("/api/diagnosis-masters/{master_id}")
def delete_diagnosis_master(
    master_id: int,
    user: dict[str, Any] = Depends(auth.require_permission(right="delete")),
):
    if not db.delete_diagnosis_master(master_id):
        raise HTTPException(status_code=404, detail="Diagnosis master not found")
    return {"ok": True}


class SendReportPayload(BaseModel):
    channel: str  # email | telegram | whatsapp
    recipient: str = ""
    message: str = ""


@app.post("/api/studies/{study_uid}/send")
async def send_study_report(
    study_uid: str,
    payload: SendReportPayload,
    user: dict[str, Any] = Depends(auth.require_permission(right="read")),
):
    study = db.get_study_detail(study_uid)
    if not study:
        raise HTTPException(status_code=404, detail="Study not found")
    cfg = db.get_messaging_config()
    pdf_bytes = export_study_pdf_bytes(
        study,
        study.get("instances", []),
        include_header=True,
        branding=db.get_branding(),
        layout_cfg=db.get_report_layout_config(),
    )
    safe_name = (study.get("patient_name") or "Patient").replace("^", "_").replace(" ", "_")
    filename = f"{safe_name}_Report.pdf"
    pname = (study.get("patient_name") or "Patient").replace("^", " ").strip()
    default_msg = (
        f"Radiology Report for {pname} (ID: {study.get('patient_id') or '-'}, "
        f"Modality: {study.get('modality') or '-'}, Date: {study.get('study_date') or '-'})."
    )
    text_body = (payload.message or "").strip() or default_msg
    ch = payload.channel.strip().lower()

    try:
        if ch == "email":
            if not payload.recipient.strip():
                raise ValueError("Recipient email address is required.")
            res = await asyncio.to_thread(
                messaging.send_report_email,
                cfg,
                payload.recipient,
                f"Radiology Report: {pname}",
                text_body,
                pdf_bytes,
                filename,
            )
        elif ch == "telegram":
            res = await asyncio.to_thread(
                messaging.send_report_telegram,
                cfg,
                payload.recipient,
                text_body,
                pdf_bytes,
                filename,
            )
        elif ch == "whatsapp":
            wa_text = f"{text_body}\n\n{study.get('clinical_notes') or ''}".strip()
            res = await asyncio.to_thread(
                messaging.send_report_whatsapp,
                cfg,
                payload.recipient,
                wa_text,
                pdf_bytes,
                filename,
            )
        else:
            raise HTTPException(status_code=400, detail="Unsupported channel. Use email, telegram, or whatsapp.")
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"Send failed: {exc}")

    db.add_auth_log(user["username"], f"REPORT_SENT_{ch.upper()}", "", f"Sent report for {pname} to {payload.recipient or 'default'}")
    return res


@app.get("/api/instances/{sop_uid}/frame/{frame_index}")
def get_instance_frame(
    sop_uid: str,
    frame_index: int = 0,
    wc: float | None = Query(default=None),
    ww: float | None = Query(default=None),
    invert: bool = False,
    rotate: int = 0,
    flip_h: bool = False,
    flip_v: bool = False,
    brightness: float = 1.0,
    contrast: float = 1.0,
    colormap: str = "none",
    user: dict[str, Any] = Depends(auth.require_permission(screen="viewer", right="read")),
):
    inst = db.get_instance(sop_uid)
    if not inst or not os.path.exists(inst["file_path"]):
        raise HTTPException(status_code=404, detail="Instance not found")
    png_bytes = render_frame_png(
        inst["file_path"],
        frame_index=frame_index,
        wc=wc,
        ww=ww,
        invert=invert,
        rotate=rotate,
        flip_h=flip_h,
        flip_v=flip_v,
        brightness=brightness,
        contrast=contrast,
        colormap=colormap,
    )
    return Response(content=png_bytes, media_type="image/png")


@app.get("/api/instances/{sop_uid}/auto-window")
def get_instance_auto_window(
    sop_uid: str,
    frame_index: int = 0,
    user: dict[str, Any] = Depends(auth.require_permission(screen="viewer", right="read")),
):
    inst = db.get_instance(sop_uid)
    if not inst or not os.path.exists(inst["file_path"]):
        raise HTTPException(status_code=404, detail="Instance not found")
    return compute_auto_window(inst["file_path"], frame_index=frame_index)


@app.get("/api/instances/{sop_uid}/tags")
def get_instance_tags(
    sop_uid: str,
    user: dict[str, Any] = Depends(auth.require_permission(screen="viewer", right="read")),
):
    inst = db.get_instance(sop_uid)
    if not inst or not os.path.exists(inst["file_path"]):
        raise HTTPException(status_code=404, detail="Instance not found")
    ds = load_dicom(inst["file_path"])
    return {"tags": extract_dicom_tags(ds)}


@app.put("/api/instances/{sop_uid}/edits")
def save_instance_edits(
    sop_uid: str,
    payload: InstanceEditsPayload,
    user: dict[str, Any] = Depends(auth.require_permission(screen="viewer", right="write")),
):
    ok = db.save_instance_edits(sop_uid, payload.annotations, payload.adjustments)
    if not ok:
        raise HTTPException(status_code=404, detail="Instance not found")
    return {"ok": True}


@app.get("/api/instances/{sop_uid}/export.dcm")
def export_instance_dicom(
    sop_uid: str,
    burn: bool = True,
    user: dict[str, Any] = Depends(auth.require_permission(screen="viewer", right="read")),
):
    inst = db.get_instance(sop_uid)
    if not inst or not os.path.exists(inst["file_path"]):
        raise HTTPException(status_code=404, detail="Instance not found")
    study = db.get_study_detail(inst["study_instance_uid"]) or {}
    dcm_bytes = export_modified_dicom_bytes(
        inst["file_path"],
        study_meta=study,
        annotations=inst.get("annotations", []),
        adjustments=inst.get("adjustments", {}),
        burn_annotations=burn,
    )
    return Response(
        content=dcm_bytes,
        media_type="application/dicom",
        headers={"Content-Disposition": f'attachment; filename="{sop_uid}_modified.dcm"'},
    )


@app.get("/api/instances/{sop_uid}/export.png")
def export_instance_png(
    sop_uid: str,
    frame_index: int = 0,
    user: dict[str, Any] = Depends(auth.require_permission(screen="viewer", right="read")),
):
    inst = db.get_instance(sop_uid)
    if not inst or not os.path.exists(inst["file_path"]):
        raise HTTPException(status_code=404, detail="Instance not found")
    adj = inst.get("adjustments", {})
    img = render_frame_image(
        inst["file_path"],
        frame_index=frame_index,
        wc=adj.get("wc"),
        ww=adj.get("ww"),
        invert=bool(adj.get("invert", False)),
        rotate=int(adj.get("rotate", 0)),
        flip_h=bool(adj.get("flip_h", False)),
        flip_v=bool(adj.get("flip_v", False)),
        brightness=float(adj.get("brightness", 1.0)),
        contrast=float(adj.get("contrast", 1.0)),
        colormap=str(adj.get("colormap", "none")),
    )
    img = draw_annotations_on_image(img, inst.get("annotations", []))
    import io

    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return Response(
        content=buf.getvalue(),
        media_type="image/png",
        headers={"Content-Disposition": f'attachment; filename="{sop_uid}_annotated.png"'},
    )


@app.websocket("/ws")
async def websocket_endpoint(ws: WebSocket):
    token = ws.cookies.get(auth.SESSION_COOKIE_NAME)
    if not token or not db.get_session_user(token):
        await ws.close(code=1008)
        return
    await ws_manager.connect(ws)
    try:
        while True:
            await ws.receive_text()
    except WebSocketDisconnect:
        ws_manager.disconnect(ws)


# --- /db_manager Master-Password Protected Portal ---

import secrets as _dbm_secrets
from fastapi.responses import FileResponse

_DB_MANAGER_TOKENS: dict[str, float] = {}
_DB_MANAGER_COOKIE = "cliniview_dbm_token"


def _require_db_manager_auth(request: Request) -> None:
    import time
    token = request.cookies.get(_DB_MANAGER_COOKIE) or request.headers.get("X-DB-Manager-Token", "")
    exp = _DB_MANAGER_TOKENS.get(token)
    if not exp or exp < time.time():
        _DB_MANAGER_TOKENS.pop(token, None)
        raise HTTPException(status_code=401, detail="Master password authentication required")


class DBManagerAuthPayload(BaseModel):
    master_password: str


class DBManagerPasswordPayload(BaseModel):
    current_password: str
    new_password: str


@app.get("/db_manager")
def db_manager_page():
    return FileResponse(str(STATIC_DIR / "db_manager.html"))


@app.post("/api/db-manager/auth")
def db_manager_auth(payload: DBManagerAuthPayload, request: Request):
    import time
    ip = request.client.host if request.client else ""
    if not db.verify_db_manager_master_password(payload.master_password):
        db.add_auth_log("db_manager", "DBM_AUTH_FAILED", ip, "Invalid master password attempt on /db_manager")
        raise HTTPException(status_code=401, detail="Invalid master password")
    token = _dbm_secrets.token_urlsafe(32)
    _DB_MANAGER_TOKENS[token] = time.time() + 1800  # 30 min session
    db.add_auth_log("db_manager", "DBM_AUTH_SUCCESS", ip, "Authenticated on /db_manager")
    resp = JSONResponse({"ok": True, "token": token})
    resp.set_cookie(key=_DB_MANAGER_COOKIE, value=token, httponly=True, samesite="lax", max_age=1800)
    return resp


@app.post("/api/db-manager/logout")
def db_manager_logout(request: Request):
    token = request.cookies.get(_DB_MANAGER_COOKIE) or request.headers.get("X-DB-Manager-Token", "")
    _DB_MANAGER_TOKENS.pop(token, None)
    resp = JSONResponse({"ok": True})
    resp.delete_cookie(_DB_MANAGER_COOKIE)
    return resp


@app.get("/api/db-manager/list")
def db_manager_list(request: Request):
    _require_db_manager_auth(request)
    return {"databases": db.list_available_databases()}


@app.get("/api/db-manager/backup/{db_id}")
def db_manager_backup(db_id: str, request: Request):
    _require_db_manager_auth(request)
    try:
        filename, data = db.backup_database_by_id_bytes(db_id)
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc))
    ip = request.client.host if request.client else ""
    db.add_auth_log("db_manager", "DBM_BACKUP", ip, f"Downloaded backup '{filename}' via /db_manager")
    return Response(
        content=data,
        media_type="application/octet-stream",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


@app.get("/api/db-manager/backup-full/{db_id}")
def db_manager_backup_full(db_id: str, request: Request):
    _require_db_manager_auth(request)
    try:
        filename, data = db.backup_full_package_bytes(db_id)
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc))
    ip = request.client.host if request.client else ""
    db.add_auth_log("db_manager", "DBM_FULL_BACKUP", ip, f"Downloaded full DB+Images backup '{filename}' via /db_manager")
    return Response(
        content=data,
        media_type="application/zip",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


@app.post("/api/db-manager/import")
async def db_manager_import(request: Request, file: UploadFile = File(...)):
    _require_db_manager_auth(request)
    raw = await file.read()
    try:
        info = db.import_database_bytes(file.filename or "imported.db", raw)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    ip = request.client.host if request.client else ""
    db.add_auth_log("db_manager", "DBM_IMPORT", ip, f"Imported non-overlapping DB '{info['name']}' via /db_manager")
    return {"ok": True, "database": info}


@app.post("/api/db-manager/delete/{db_id}")
def db_manager_delete_db(db_id: str, payload: DBManagerAuthPayload, request: Request):
    _require_db_manager_auth(request)
    ip = request.client.host if request.client else ""
    if not db.verify_db_manager_master_password(payload.master_password):
        db.add_dbm_security_log("DBM_DELETE_DENIED", ip, f"Invalid master password when deleting '{db_id}'")
        raise HTTPException(status_code=401, detail="Invalid master password")
    try:
        deleted_name = db.delete_database_by_id(db_id)
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc))
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    db.add_dbm_security_log("DBM_DB_DELETED", ip, f"Deleted database '{deleted_name}' via /db_manager")
    db.add_auth_log("db_manager", "DBM_DB_DELETED", ip, f"Deleted database '{deleted_name}' via /db_manager")
    return {"ok": True, "deleted": deleted_name}


@app.get("/api/db-manager/security-logs")
def db_manager_security_logs(request: Request):
    _require_db_manager_auth(request)
    return {"logs": db.list_dbm_security_logs(100)}


@app.post("/api/db-manager/password")
def db_manager_change_password(payload: DBManagerPasswordPayload, request: Request):
    _require_db_manager_auth(request)
    ip = request.client.host if request.client else ""
    if not db.verify_db_manager_master_password(payload.current_password):
        db.add_dbm_security_log("DBM_PASSWORD_CHANGE_DENIED", ip, "Incorrect current master password attempt")
        raise HTTPException(status_code=401, detail="Current master password is incorrect")
    try:
        db.set_db_manager_master_password(payload.new_password)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    db.add_dbm_security_log("DBM_PASSWORD_CHANGED", ip, "Updated /db_manager master password")
    db.add_auth_log("db_manager", "DBM_PASSWORD_CHANGED", ip, "Updated /db_manager master password")
    return {"ok": True}


class ReportLayoutPayload(BaseModel):
    header_mode: str = "both"
    header_align: str = "left"
    show_header_line: bool = True
    show_barcode: bool = True
    patient_layout: str = "classic_split"
    consultant_position: str = "both"
    consultant_align: str = "right"


@app.get("/api/report-layout")
def get_report_layout(
    user: dict[str, Any] = Depends(auth.require_permission(right="read")),
):
    return {"config": db.get_report_layout_config()}


@app.post("/api/report-layout")
def save_report_layout(
    payload: ReportLayoutPayload,
    user: dict[str, Any] = Depends(auth.require_permission(right="write")),
):
    cfg = db.save_report_layout_config(payload.model_dump())
    db.add_auth_log(user["username"], "REPORT_LAYOUT_UPDATED", "", f"Updated PDF report layout: {cfg['patient_layout']}")
    return {"ok": True, "config": cfg}


@app.get("/api/report-layout/preview.pdf")
def preview_report_layout(
    header_mode: str = "both",
    header_align: str = "left",
    show_header_line: bool = True,
    show_barcode: bool = True,
    patient_layout: str = "classic_split",
    consultant_position: str = "both",
    consultant_align: str = "right",
    user: dict[str, Any] = Depends(auth.require_permission(right="read")),
):
    sample_study = {
        "patient_name": "LAXMIBEN V CHAUDHARY 45Y REF DR MOHSINALI MANSURI",
        "patient_id": "1412002",
        "patient_birth_date": "19810412",
        "patient_sex": "F",
        "study_date": "20261214",
        "accession_number": "ACC-2026-009",
        "modality": "CR",
        "referring_physician": "Dr. Mohsinali Mansuri",
        "performing_physician": "Dr. AbidHusain S. Sheliya",
        "institution_name": db.get_branding().get("company_name") or "Medical Imaging Center",
        "study_description": "X RAY ABDOMEN STANDING",
        "clinical_notes": "X RAY ABDOMEN STANDING:\n\nNo evidence of abnormal airfluid levels in abdomen.\nNo e/o free gas under domes of diaphragm.\nNo radioopacity is noted in abdomen.",
    }
    cfg = {
        "header_mode": header_mode,
        "header_align": header_align,
        "show_header_line": show_header_line,
        "show_barcode": show_barcode,
        "patient_layout": patient_layout,
        "consultant_position": consultant_position,
        "consultant_align": consultant_align,
    }
    pdf_bytes = export_study_pdf_bytes(
        sample_study,
        [],
        include_header=(header_mode != "none"),
        branding=db.get_branding(),
        layout_cfg=cfg,
    )
    return Response(
        content=pdf_bytes,
        media_type="application/pdf",
        headers={"Content-Disposition": 'inline; filename="Layout_Preview.pdf"'},
    )


@app.get("/favicon.ico")
def get_favicon():
    custom_ico = BASE_DIR / "data" / "custom_shortcut.ico"
    target = custom_ico if custom_ico.exists() else (STATIC_DIR / "app_icon.ico")
    return FileResponse(str(target), media_type="image/x-icon")


app.mount("/", StaticFiles(directory=str(STATIC_DIR), html=True), name="static")
