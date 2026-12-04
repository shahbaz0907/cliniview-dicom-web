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
from fastapi import FastAPI, File, HTTPException, Query, UploadFile, WebSocket, WebSocketDisconnect
from fastapi.responses import Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from app import database as db
from app.config import BASE_DIR, RuntimeConfig, load_runtime_config, save_runtime_config
from app.dicom_engine import (
    DicomSCPManager,
    fetch_study_from_machine,
    ingest_dicom_dataset,
    query_machine_studies,
    test_machine_echo,
)
from app.image_processor import (
    draw_annotations_on_image,
    export_modified_dicom_bytes,
    export_study_pdf_bytes,
    extract_dicom_tags,
    load_dicom,
    render_frame_image,
    render_frame_png,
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
    scp_manager.start()
    yield
    scp_manager.stop()


app = FastAPI(title="GE LOGIQ Totus Web DICOM Workstation", lifespan=lifespan)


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


@app.get("/api/status")
def get_status():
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
def update_config(payload: RuntimeConfig):
    save_runtime_config(payload)
    scp_status = scp_manager.restart()
    return {"ok": True, "config": payload.model_dump(), "scp": scp_status}


@app.post("/api/scp/restart")
def restart_scp():
    return {"ok": True, "scp": scp_manager.restart()}


@app.post("/api/machine/echo")
async def machine_echo():
    cfg = load_runtime_config()
    return await asyncio.to_thread(
        test_machine_echo,
        cfg.ge_machine_ip,
        cfg.ge_machine_port,
        cfg.ge_machine_ae_title,
        cfg.dicom_scp_ae_title,
    )


@app.post("/api/machine/query")
async def machine_query(payload: MachineQueryPayload):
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
async def machine_fetch(payload: MachineFetchPayload):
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
def network_diagnostics():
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
def get_logs(limit: int = 100):
    return {"logs": db.list_dicom_logs(limit)}


@app.get("/api/studies")
def list_studies(search: str = ""):
    return {"studies": db.list_studies(search)}


@app.post("/api/studies/upload")
async def upload_dicom_files(files: list[UploadFile] = File(...)):
    imported = []
    errors = []
    for f in files:
        try:
            raw = await f.read()
            import io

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
def get_study(study_uid: str):
    study = db.get_study_detail(study_uid)
    if not study:
        raise HTTPException(status_code=404, detail="Study not found")
    return study


@app.put("/api/studies/{study_uid}")
def update_study(study_uid: str, payload: StudyUpdatePayload):
    ok = db.update_study_metadata(study_uid, payload.model_dump())
    if not ok:
        raise HTTPException(status_code=404, detail="Study not found or no fields updated")
    return {"ok": True, "study": db.get_study_detail(study_uid)}


@app.delete("/api/studies/{study_uid}")
def remove_study(study_uid: str):
    paths = db.delete_study(study_uid)
    for p in paths:
        try:
            fp = Path(p)
            if fp.exists():
                fp.unlink()
        except Exception:
            pass
    return {"ok": True, "deleted_files": len(paths)}


@app.get("/api/studies/{study_uid}/report.pdf")
def download_study_pdf(study_uid: str):
    study = db.get_study_detail(study_uid)
    if not study:
        raise HTTPException(status_code=404, detail="Study not found")
    pdf_bytes = export_study_pdf_bytes(study, study.get("instances", []))
    safe_name = (study.get("patient_name") or "Patient").replace(" ", "_")
    return Response(
        content=pdf_bytes,
        media_type="application/pdf",
        headers={"Content-Disposition": f'attachment; filename="{safe_name}_Report.pdf"'},
    )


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


@app.get("/api/instances/{sop_uid}/tags")
def get_instance_tags(sop_uid: str):
    inst = db.get_instance(sop_uid)
    if not inst or not os.path.exists(inst["file_path"]):
        raise HTTPException(status_code=404, detail="Instance not found")
    ds = load_dicom(inst["file_path"])
    return {"tags": extract_dicom_tags(ds)}


@app.put("/api/instances/{sop_uid}/edits")
def save_instance_edits(sop_uid: str, payload: InstanceEditsPayload):
    ok = db.save_instance_edits(sop_uid, payload.annotations, payload.adjustments)
    if not ok:
        raise HTTPException(status_code=404, detail="Instance not found")
    return {"ok": True}


@app.get("/api/instances/{sop_uid}/export.dcm")
def export_instance_dicom(sop_uid: str, burn: bool = True):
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
def export_instance_png(sop_uid: str, frame_index: int = 0):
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
    await ws_manager.connect(ws)
    try:
        while True:
            await ws.receive_text()
    except WebSocketDisconnect:
        ws_manager.disconnect(ws)


app.mount("/", StaticFiles(directory=str(STATIC_DIR), html=True), name="static")
