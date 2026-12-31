from __future__ import annotations

import logging
import socket
import threading
from pathlib import Path
from typing import Any, Callable

import pydicom
from pydicom.dataset import Dataset
from pynetdicom import (
    AE,
    AllStoragePresentationContexts,
    QueryRetrievePresentationContexts,
    VerificationPresentationContexts,
    evt,
)
from pynetdicom.sop_class import (
    ModalityWorklistInformationFind,
    StudyRootQueryRetrieveInformationModelFind,
    StudyRootQueryRetrieveInformationModelGet,
    StudyRootQueryRetrieveInformationModelMove,
    Verification,
)

from app import database as db
from app.config import STORAGE_PATH, load_runtime_config

logger = logging.getLogger("logiq_dicom")


def _safe_str(ds: Dataset, tag: str, default: str = "") -> str:
    val = getattr(ds, tag, None)
    if val is None:
        return default
    return str(val).strip()


def _extract_pixel_spacing_mm(ds: Dataset) -> tuple[float, float]:
    """Extract pixel spacing in mm from PixelSpacing or Ultrasound Region Calibration."""
    ps = getattr(ds, "PixelSpacing", None)
    if ps and len(ps) >= 2:
        try:
            return float(ps[0]), float(ps[1])
        except Exception:
            pass
    # GE LOGIQ ultrasound machines typically store physical delta in cm/pixel inside SequenceOfUltrasoundRegions
    regions = getattr(ds, "SequenceOfUltrasoundRegions", None)
    if regions and len(regions) > 0:
        r0 = regions[0]
        dx = getattr(r0, "PhysicalDeltaX", None)
        dy = getattr(r0, "PhysicalDeltaY", None)
        if dx is not None and dy is not None:
            try:
                # PhysicalDeltaX/Y are in cm per pixel (if PhysicalUnitsXDirection == 3)
                return abs(float(dx)) * 10.0, abs(float(dy)) * 10.0
            except Exception:
                pass
    return 0.0, 0.0


def _extract_window(ds: Dataset) -> tuple[float, float]:
    wc = getattr(ds, "WindowCenter", None)
    ww = getattr(ds, "WindowWidth", None)
    try:
        if isinstance(wc, (list, pydicom.multival.MultiValue)):
            wc = wc[0]
        if isinstance(ww, (list, pydicom.multival.MultiValue)):
            ww = ww[0]
        if wc is not None and ww is not None and float(ww) > 0:
            return float(wc), float(ww)
    except Exception:
        pass
    try:
        arr = ds.pixel_array.astype(float)
        mn, mx = float(arr.min()), float(arr.max())
        if mx > mn:
            return (mn + mx) / 2.0, mx - mn
    except Exception:
        pass
    bits = int(getattr(ds, "BitsStored", 8) or 8)
    max_val = float((1 << bits) - 1) if bits > 8 else 255.0
    return max_val / 2.0, max_val + 1.0


def detect_modality_and_label(ds: Dataset) -> tuple[str, str]:
    """Identify modality (US/UG, X-Ray CR/DX, CT Scan, MRI) from DICOM tags & SOPClassUID."""
    mod = _safe_str(ds, "Modality", "").upper()
    sop = _safe_str(ds, "SOPClassUID", "")
    desc = f"{_safe_str(ds, 'SeriesDescription', '')} {_safe_str(ds, 'StudyDescription', '')}".upper()

    if sop.startswith("1.2.840.10008.5.1.4.1.1.2") or mod == "CT":
        return "CT", "CT Scan"
    if sop.startswith("1.2.840.10008.5.1.4.1.1.4") or mod == "MR":
        return "MR", "MRI"
    if sop.startswith("1.2.840.10008.5.1.4.1.1.6") or sop.startswith("1.2.840.10008.5.1.4.1.1.3") or mod == "US":
        return "US", "Ultrasound (UG)"
    if sop.startswith("1.2.840.10008.5.1.4.1.1.1") or mod in ("CR", "DX", "RG", "DR", "PX", "IO", "MG"):
        return mod or "CR", "X-Ray"

    if any(k in desc for k in ("MRI", "MR ", "T1", "T2", "FLAIR", "DWI")):
        return "MR", "MRI"
    if any(k in desc for k in ("CT ", "TRIPHASIC", "NCCT", "CECT", "HRCT", "ABDOMEN PLAIN")):
        return "CT", "CT Scan"
    if any(k in desc for k in ("X-RAY", "XRAY", "CHEST PA", "AP VIEW", "RADIOLOGY")):
        return "CR", "X-Ray"
    if any(k in desc for k in ("USG", "ULTRASOUND", "DOPPLER", "ANC", "OBS", "4D")):
        return "US", "Ultrasound (UG)"

    return mod or "US", (mod or "Ultrasound (UG)")


def ingest_dicom_dataset(
    ds: Dataset,
    calling_ae: str = "",
    source_ip: str = "",
) -> dict[str, Any]:
    """Save a DICOM dataset to disk and index it in SQLite."""
    study_uid = _safe_str(ds, "StudyInstanceUID") or pydicom.uid.generate_uid()
    series_uid = _safe_str(ds, "SeriesInstanceUID") or pydicom.uid.generate_uid()
    sop_uid = _safe_str(ds, "SOPInstanceUID") or pydicom.uid.generate_uid()

    dest_dir = STORAGE_PATH / study_uid / series_uid
    dest_dir.mkdir(parents=True, exist_ok=True)
    dest_file = dest_dir / f"{sop_uid}.dcm"

    ds.save_as(str(dest_file), write_like_original=False)

    px_x, px_y = _extract_pixel_spacing_mm(ds)
    wc, ww = _extract_window(ds)
    modality, modality_label = detect_modality_and_label(ds)

    db.upsert_study(
        {
            "study_instance_uid": study_uid,
            "patient_name": _safe_str(ds, "PatientName", "Unknown"),
            "patient_id": _safe_str(ds, "PatientID", ""),
            "patient_birth_date": _safe_str(ds, "PatientBirthDate", ""),
            "patient_sex": _safe_str(ds, "PatientSex", ""),
            "study_date": _safe_str(ds, "StudyDate", ""),
            "study_time": _safe_str(ds, "StudyTime", ""),
            "study_description": _safe_str(ds, "StudyDescription", ""),
            "referring_physician": _safe_str(ds, "ReferringPhysicianName", ""),
            "performing_physician": _safe_str(ds, "PerformingPhysicianName", ""),
            "institution_name": _safe_str(ds, "InstitutionName", ""),
            "accession_number": _safe_str(ds, "AccessionNumber", ""),
            "modality": modality,
            "calling_ae_title": calling_ae,
            "source_ip": source_ip,
        }
    )

    db.upsert_series(
        {
            "series_instance_uid": series_uid,
            "study_instance_uid": study_uid,
            "series_number": _safe_str(ds, "SeriesNumber", "1"),
            "series_description": _safe_str(ds, "SeriesDescription", ""),
            "modality": modality,
        }
    )

    db.upsert_instance(
        {
            "sop_instance_uid": sop_uid,
            "series_instance_uid": series_uid,
            "study_instance_uid": study_uid,
            "sop_class_uid": _safe_str(ds, "SOPClassUID", ""),
            "instance_number": int(getattr(ds, "InstanceNumber", 1) or 1),
            "file_path": str(dest_file),
            "rows": int(getattr(ds, "Rows", 0) or 0),
            "columns": int(getattr(ds, "Columns", 0) or 0),
            "number_of_frames": int(getattr(ds, "NumberOfFrames", 1) or 1),
            "pixel_spacing_x": px_x,
            "pixel_spacing_y": px_y,
            "photometric_interpretation": _safe_str(ds, "PhotometricInterpretation", ""),
            "window_center": wc,
            "window_width": ww,
        }
    )

    return {
        "study_instance_uid": study_uid,
        "series_instance_uid": series_uid,
        "sop_instance_uid": sop_uid,
        "patient_name": _safe_str(ds, "PatientName", "Unknown"),
        "modality": modality,
        "modality_label": modality_label,
    }


class DicomSCPManager:
    """Manages the local DICOM SCP listener so imaging machines can push images & verify."""

    def __init__(self, on_image_received: Callable[[dict[str, Any]], None] | None = None):
        self._server = None
        self._lock = threading.Lock()
        self._running = False
        self._last_error: str | None = None
        self._ae_title = "LOGIQ_WEB_SCP"
        self._port = 104
        self._on_image_received = on_image_received

    @property
    def status(self) -> dict[str, Any]:
        return {
            "running": self._running,
            "ae_title": self._ae_title,
            "port": self._port,
            "last_error": self._last_error,
        }

    def start(self) -> dict[str, Any]:
        with self._lock:
            if self._running:
                return self.status
            cfg = load_runtime_config()
            self._ae_title = cfg.dicom_scp_ae_title
            self._port = cfg.dicom_scp_port
            self._last_error = None

            try:
                ae = AE(ae_title=self._ae_title)
                ae.maximum_pdu_size = 0  # Unlimited PDU for fast ultrasound cine transfer

                for cx in VerificationPresentationContexts:
                    ae.add_supported_context(cx.abstract_syntax, cx.transfer_syntax)
                for cx in AllStoragePresentationContexts:
                    ae.add_supported_context(cx.abstract_syntax, cx.transfer_syntax)
                for cx in QueryRetrievePresentationContexts:
                    ae.add_supported_context(cx.abstract_syntax, cx.transfer_syntax)
                ae.add_supported_context(ModalityWorklistInformationFind)

                handlers = [
                    (evt.EVT_C_ECHO, self._handle_echo),
                    (evt.EVT_C_STORE, self._handle_store),
                    (evt.EVT_ACCEPTED, self._handle_accepted),
                    (evt.EVT_REJECTED, self._handle_rejected),
                ]

                self._server = ae.start_server(
                    ("0.0.0.0", self._port),
                    block=False,
                    evt_handlers=handlers,
                )
                self._running = True
                db.add_dicom_log(
                    "SCP_START",
                    "OK",
                    f"DICOM SCP listening on 0.0.0.0:{self._port} (AE: {self._ae_title})",
                )
                logger.info("DICOM SCP started on port %s AE %s", self._port, self._ae_title)
            except Exception as exc:
                self._running = False
                self._last_error = str(exc)
                db.add_dicom_log("SCP_START", "ERROR", f"Failed to start SCP on port {self._port}: {exc}")
                logger.exception("Failed to start DICOM SCP")
            return self.status

    def stop(self) -> dict[str, Any]:
        with self._lock:
            if self._server is not None:
                try:
                    self._server.shutdown()
                except Exception:
                    pass
                self._server = None
            self._running = False
            db.add_dicom_log("SCP_STOP", "OK", "DICOM SCP stopped")
            return self.status

    def restart(self) -> dict[str, Any]:
        self.stop()
        return self.start()

    def _get_peer_info(self, event) -> tuple[str, str]:
        try:
            assoc = event.assoc
            req = assoc.requestor
            ae_title = getattr(req, "ae_title", "") or ""
            ip = getattr(req, "address", "") or ""
            return str(ae_title).strip(), str(ip).strip()
        except Exception:
            return "", ""

    def _handle_accepted(self, event):
        ae_title, ip = self._get_peer_info(event)
        db.add_dicom_log("ASSOC_ACCEPT", "OK", "Association accepted", ae_title, ip)

    def _handle_rejected(self, event):
        ae_title, ip = self._get_peer_info(event)
        db.add_dicom_log("ASSOC_REJECT", "WARN", "Association rejected", ae_title, ip)

    def _handle_echo(self, event):
        ae_title, ip = self._get_peer_info(event)
        db.add_dicom_log("C-ECHO", "OK", "Verification ping succeeded", ae_title, ip)
        return 0x0000

    def _handle_store(self, event):
        ae_title, ip = self._get_peer_info(event)
        try:
            ds = event.dataset
            ds.file_meta = event.file_meta
            info = ingest_dicom_dataset(ds, calling_ae=ae_title, source_ip=ip)
            db.add_dicom_log(
                "C-STORE",
                "OK",
                f"Received {info['modality']} image for {info['patient_name']}",
                ae_title,
                ip,
            )
            if self._on_image_received:
                self._on_image_received(info)
            return 0x0000
        except Exception as exc:
            logger.exception("Error handling C-STORE")
            db.add_dicom_log("C-STORE", "ERROR", f"Store failed: {exc}", ae_title, ip)
            return 0xC000


def test_machine_echo(
    remote_ip: str,
    remote_port: int,
    remote_ae: str,
    local_ae: str,
    timeout: float = 4.0,
) -> dict[str, Any]:
    """Check TCP reachability and run DICOM C-ECHO to the imaging machine."""
    # Step 1: Quick TCP port test
    try:
        with socket.create_connection((remote_ip, int(remote_port)), timeout=timeout):
            pass
    except Exception as exc:
        msg = f"TCP connection to {remote_ip}:{remote_port} failed: {exc}"
        db.add_dicom_log("SCU_ECHO", "ERROR", msg, remote_ae, remote_ip)
        return {
            "ok": False,
            "tcp_reachable": False,
            "dicom_echo": False,
            "message": msg,
        }

    # Step 2: DICOM C-ECHO
    ae = AE(ae_title=local_ae)
    ae.acse_timeout = timeout
    ae.dimse_timeout = timeout
    ae.network_timeout = timeout
    ae.add_requested_context(Verification)
    assoc = ae.associate(remote_ip, int(remote_port), ae_title=remote_ae)
    if assoc.is_established:
        status = assoc.send_c_echo()
        assoc.release()
        if status and status.Status == 0x0000:
            msg = f"C-ECHO succeeded with {remote_ae} ({remote_ip}:{remote_port})"
            db.add_dicom_log("SCU_ECHO", "OK", msg, remote_ae, remote_ip)
            return {"ok": True, "tcp_reachable": True, "dicom_echo": True, "message": msg}
        msg = f"Association established, but C-ECHO returned status {getattr(status, 'Status', 'None')}"
        db.add_dicom_log("SCU_ECHO", "WARN", msg, remote_ae, remote_ip)
        return {"ok": False, "tcp_reachable": True, "dicom_echo": False, "message": msg}

    msg = (
        f"TCP port {remote_port} is open on {remote_ip}, but DICOM association with AE '{remote_ae}' was rejected. "
        "Verify Calling AE Title on the imaging machine's DICOM settings."
    )
    db.add_dicom_log("SCU_ECHO", "ERROR", msg, remote_ae, remote_ip)
    return {"ok": False, "tcp_reachable": True, "dicom_echo": False, "message": msg}


def query_machine_studies(
    remote_ip: str,
    remote_port: int,
    remote_ae: str,
    local_ae: str,
    patient_name: str = "",
    patient_id: str = "",
    study_date: str = "",
) -> dict[str, Any]:
    """Query studies stored on the imaging machine via DICOM C-FIND."""
    ae = AE(ae_title=local_ae)
    ae.acse_timeout = 8.0
    ae.dimse_timeout = 10.0
    ae.add_requested_context(StudyRootQueryRetrieveInformationModelFind)

    ds = Dataset()
    ds.QueryRetrieveLevel = "STUDY"
    ds.PatientName = f"*{patient_name}*" if patient_name else ""
    ds.PatientID = patient_id or ""
    ds.PatientBirthDate = ""
    ds.PatientSex = ""
    ds.StudyDate = study_date or ""
    ds.StudyTime = ""
    ds.StudyDescription = ""
    ds.AccessionNumber = ""
    ds.ModalitiesInStudy = ""
    ds.StudyInstanceUID = ""
    ds.NumberOfStudyRelatedInstances = ""

    assoc = ae.associate(remote_ip, int(remote_port), ae_title=remote_ae)
    if not assoc.is_established:
        msg = f"Failed to associate with {remote_ae} ({remote_ip}:{remote_port}) for C-FIND"
        db.add_dicom_log("C-FIND", "ERROR", msg, remote_ae, remote_ip)
        return {"ok": False, "studies": [], "message": msg}

    results: list[dict[str, Any]] = []
    responses = assoc.send_c_find(ds, StudyRootQueryRetrieveInformationModelFind)
    for status, identifier in responses:
        if status and status.Status in (0xFF00, 0xFF01) and identifier is not None:
            results.append(
                {
                    "study_instance_uid": _safe_str(identifier, "StudyInstanceUID"),
                    "patient_name": _safe_str(identifier, "PatientName"),
                    "patient_id": _safe_str(identifier, "PatientID"),
                    "study_date": _safe_str(identifier, "StudyDate"),
                    "study_description": _safe_str(identifier, "StudyDescription"),
                    "modality": _safe_str(identifier, "ModalitiesInStudy", "US"),
                    "instances": _safe_str(identifier, "NumberOfStudyRelatedInstances", ""),
                }
            )
    assoc.release()
    db.add_dicom_log("C-FIND", "OK", f"Found {len(results)} studies on machine", remote_ae, remote_ip)
    return {"ok": True, "studies": results, "message": f"Found {len(results)} studies"}


def fetch_study_from_machine(
    remote_ip: str,
    remote_port: int,
    remote_ae: str,
    local_ae: str,
    study_uid: str,
) -> dict[str, Any]:
    """Fetch a study from the imaging machine using C-MOVE, falling back to C-GET."""
    ae = AE(ae_title=local_ae)
    ae.acse_timeout = 10.0
    ae.dimse_timeout = 30.0
    ae.add_requested_context(StudyRootQueryRetrieveInformationModelMove)
    ae.add_requested_context(StudyRootQueryRetrieveInformationModelGet)
    for cx in AllStoragePresentationContexts:
        ae.add_requested_context(cx.abstract_syntax, cx.transfer_syntax)

    ds = Dataset()
    ds.QueryRetrieveLevel = "STUDY"
    ds.StudyInstanceUID = study_uid

    # Try C-MOVE first (machine pushes to our local SCP)
    assoc = ae.associate(remote_ip, int(remote_port), ae_title=remote_ae)
    if assoc.is_established:
        move_ok = False
        for status, _ in assoc.send_c_move(
            ds, local_ae, StudyRootQueryRetrieveInformationModelMove
        ):
            if status and status.Status == 0x0000:
                move_ok = True
        assoc.release()
        if move_ok:
            msg = f"C-MOVE completed for study {study_uid}"
            db.add_dicom_log("C-MOVE", "OK", msg, remote_ae, remote_ip)
            return {"ok": True, "method": "C-MOVE", "message": msg}

    # Fallback: C-GET over the same association
    fetched_count = 0

    def _on_get_store(event):
        nonlocal fetched_count
        try:
            cds = event.dataset
            cds.file_meta = event.file_meta
            ingest_dicom_dataset(cds, calling_ae=remote_ae, source_ip=remote_ip)
            fetched_count += 1
            return 0x0000
        except Exception:
            return 0xC000

    assoc_get = ae.associate(
        remote_ip,
        int(remote_port),
        ae_title=remote_ae,
        evt_handlers=[(evt.EVT_C_STORE, _on_get_store)],
    )
    if assoc_get.is_established:
        for status, _ in assoc_get.send_c_get(
            ds, StudyRootQueryRetrieveInformationModelGet
        ):
            pass
        assoc_get.release()
        if fetched_count > 0:
            msg = f"C-GET fetched {fetched_count} instances for study {study_uid}"
            db.add_dicom_log("C-GET", "OK", msg, remote_ae, remote_ip)
            return {"ok": True, "method": "C-GET", "fetched": fetched_count, "message": msg}

    msg = (
        "Could not pull study via C-MOVE or C-GET. Ensure this PC's AE Title & IP are "
        "registered on the imaging machine's DICOM screen, or push directly from the machine."
    )
    db.add_dicom_log("C-MOVE/GET", "ERROR", msg, remote_ae, remote_ip)
    return {"ok": False, "message": msg}
