from __future__ import annotations

import io
from pathlib import Path
from typing import Any

import numpy as np
import pydicom
from PIL import Image, ImageDraw, ImageEnhance, ImageFont, ImageOps
from pydicom.pixel_data_handlers.util import apply_modality_lut, convert_color_space
from reportlab.lib.pagesizes import A4
from reportlab.lib.utils import ImageReader
from reportlab.pdfgen import canvas


def load_dicom(file_path: str | Path) -> pydicom.Dataset:
    return pydicom.dcmread(str(file_path), force=True)


def extract_dicom_tags(ds: pydicom.Dataset) -> list[dict[str, str]]:
    tags: list[dict[str, str]] = []
    for elem in ds:
        if elem.VR == "OW" or elem.VR == "OB" or elem.tag == (0x7FE0, 0x0010):
            continue
        if elem.VR == "SQ":
            val = f"<Sequence ({len(elem.value)} items)>"
        else:
            val = str(elem.value)
            if len(val) > 200:
                val = val[:200] + "..."
        tags.append(
            {
                "tag": str(elem.tag),
                "name": elem.name,
                "vr": elem.VR,
                "value": val,
            }
        )
    return tags


def _get_frame_array(ds: pydicom.Dataset, frame_index: int = 0) -> np.ndarray:
    arr = ds.pixel_array
    n_frames = int(getattr(ds, "NumberOfFrames", 1) or 1)
    if n_frames > 1 and arr.ndim >= 3:
        idx = max(0, min(frame_index, arr.shape[0] - 1))
        arr = arr[idx]

    photo = str(getattr(ds, "PhotometricInterpretation", "")).upper()
    if "YBR" in photo and arr.ndim == 3 and arr.shape[-1] == 3:
        try:
            arr = convert_color_space(arr, photo, "RGB")
        except Exception:
            pass
    elif arr.ndim == 2:
        try:
            arr = apply_modality_lut(arr, ds)
        except Exception:
            pass
    return arr


def compute_auto_window(file_path: str | Path, frame_index: int = 0) -> dict[str, float]:
    """Compute true pixel range and recommended Window Center/Width for any modality (US, CR, DX, etc.)."""
    ds = load_dicom(file_path)
    arr = _get_frame_array(ds, frame_index).astype(np.float32)
    mn = float(arr.min())
    mx = float(arr.max())
    if mx <= mn:
        mx = mn + 255.0

    wc_tag = getattr(ds, "WindowCenter", None)
    ww_tag = getattr(ds, "WindowWidth", None)
    try:
        if isinstance(wc_tag, (list, pydicom.multival.MultiValue)):
            wc_tag = wc_tag[0]
        if isinstance(ww_tag, (list, pydicom.multival.MultiValue)):
            ww_tag = ww_tag[0]
        if wc_tag is not None and ww_tag is not None and float(ww_tag) > 0:
            return {"wc": float(wc_tag), "ww": float(ww_tag), "min": mn, "max": mx}
    except Exception:
        pass

    # For CR/DX high-bit-depth grayscale, 1st-99th percentile gives crisp contrast without blown-out whites
    modality = str(getattr(ds, "Modality", "")).upper()
    if arr.ndim == 2 and (mx - mn > 300 or modality in ("CR", "DX", "RG", "RF")):
        p_low = float(np.percentile(arr, 1))
        p_high = float(np.percentile(arr, 99))
        if p_high > p_low:
            return {
                "wc": (p_low + p_high) / 2.0,
                "ww": p_high - p_low,
                "min": mn,
                "max": mx,
            }

    return {"wc": (mn + mx) / 2.0, "ww": max(1.0, mx - mn), "min": mn, "max": mx}


def _apply_window_level(arr: np.ndarray, wc: float | None, ww: float | None) -> np.ndarray:
    arr_f = arr.astype(np.float32)
    if wc is not None and ww is not None and ww > 0:
        low = wc - ww / 2.0
        high = wc + ww / 2.0
        arr_f = np.clip((arr_f - low) / (high - low), 0.0, 1.0) * 255.0
    else:
        mn = float(arr_f.min())
        mx = float(arr_f.max())
        if mx > mn:
            arr_f = ((arr_f - mn) / (mx - mn)) * 255.0
        else:
            arr_f = np.zeros_like(arr_f)
    return arr_f.astype(np.uint8)


def _apply_colormap(img: Image.Image, colormap: str) -> Image.Image:
    if not colormap or colormap == "none":
        return img
    gray = np.array(img.convert("L"), dtype=np.float32) / 255.0
    if colormap == "sepia":
        r = np.clip(gray * 255 * 1.12, 0, 255)
        g = np.clip(gray * 255 * 0.92, 0, 255)
        b = np.clip(gray * 255 * 0.72, 0, 255)
        rgb = np.stack([r, g, b], axis=-1).astype(np.uint8)
        return Image.fromarray(rgb, mode="RGB")
    if colormap == "doppler":
        r = np.clip(np.sin(gray * np.pi) * 255 * 1.3, 0, 255)
        g = np.clip(np.power(gray, 1.6) * 255, 0, 255)
        b = np.clip((1.0 - gray) * 180 * (gray > 0.05), 0, 255)
        rgb = np.stack([r, g, b], axis=-1).astype(np.uint8)
        return Image.fromarray(rgb, mode="RGB")
    if colormap == "cyan":
        r = np.clip(gray * 120, 0, 255)
        g = np.clip(gray * 235, 0, 255)
        b = np.clip(gray * 255, 0, 255)
        rgb = np.stack([r, g, b], axis=-1).astype(np.uint8)
        return Image.fromarray(rgb, mode="RGB")
    return img


def render_frame_image(
    file_path: str | Path,
    frame_index: int = 0,
    wc: float | None = None,
    ww: float | None = None,
    invert: bool = False,
    rotate: int = 0,
    flip_h: bool = False,
    flip_v: bool = False,
    brightness: float = 1.0,
    contrast: float = 1.0,
    colormap: str = "none",
) -> Image.Image:
    ds = load_dicom(file_path)
    arr = _get_frame_array(ds, frame_index)
    photo = str(getattr(ds, "PhotometricInterpretation", "")).upper()

    if arr.ndim == 2:
        u8 = _apply_window_level(arr, wc, ww)
        if photo == "MONOCHROME1":
            u8 = 255 - u8
        img = Image.fromarray(u8, mode="L").convert("RGB")
    else:
        if arr.dtype != np.uint8:
            u8 = _apply_window_level(arr, wc, ww)
        else:
            u8 = arr
            if wc is not None and ww is not None and ww > 0 and (wc != 128 or ww != 256):
                u8 = _apply_window_level(arr, wc, ww)
        img = Image.fromarray(u8[..., :3], mode="RGB")

    if invert:
        img = ImageOps.invert(img)
    if abs(brightness - 1.0) > 0.01:
        img = ImageEnhance.Brightness(img).enhance(brightness)
    if abs(contrast - 1.0) > 0.01:
        img = ImageEnhance.Contrast(img).enhance(contrast)
    if colormap and colormap != "none":
        img = _apply_colormap(img, colormap)
    if flip_h:
        img = ImageOps.mirror(img)
    if flip_v:
        img = ImageOps.flip(img)
    if rotate % 360 != 0:
        img = img.rotate(-rotate, expand=True)
    return img


def render_frame_png(file_path: str | Path, **kwargs: Any) -> bytes:
    img = render_frame_image(file_path, **kwargs)
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


def draw_annotations_on_image(
    img: Image.Image, annotations: list[dict[str, Any]]
) -> Image.Image:
    """Burn doctor measurements and annotations onto a PIL Image."""
    if not annotations:
        return img
    out = img.copy()
    draw = ImageDraw.Draw(out)
    font = ImageFont.load_default()

    for ann in annotations:
        kind = ann.get("type")
        color = ann.get("color", "#00e5ff")
        label = ann.get("label", "")

        if kind == "line":
            x1, y1 = float(ann["x1"]), float(ann["y1"])
            x2, y2 = float(ann["x2"]), float(ann["y2"])
            draw.line([(x1, y1), (x2, y2)], fill=color, width=2)
            for px, py in ((x1, y1), (x2, y2)):
                draw.ellipse([(px - 3, py - 3), (px + 3, py + 3)], fill=color)
            if label:
                draw.text(((x1 + x2) / 2 + 4, (y1 + y2) / 2 - 12), label, fill=color, font=font)

        elif kind == "ellipse":
            x1, y1 = float(ann["x1"]), float(ann["y1"])
            x2, y2 = float(ann["x2"]), float(ann["y2"])
            lx, rx = min(x1, x2), max(x1, x2)
            ty, by = min(y1, y2), max(y1, y2)
            draw.ellipse([(lx, ty), (rx, by)], outline=color, width=2)
            if label:
                draw.text((lx + 4, ty - 14), label, fill=color, font=font)

        elif kind == "arrow":
            x1, y1 = float(ann["x1"]), float(ann["y1"])
            x2, y2 = float(ann["x2"]), float(ann["y2"])
            draw.line([(x1, y1), (x2, y2)], fill=color, width=2)
            draw.ellipse([(x2 - 4, y2 - 4), (x2 + 4, y2 + 4)], fill=color)
            if label:
                draw.text((x1 + 4, y1 - 14), label, fill=color, font=font)

        elif kind == "angle":
            pts = ann.get("points", [])
            if len(pts) >= 3:
                draw.line([(pts[0][0], pts[0][1]), (pts[1][0], pts[1][1])], fill=color, width=2)
                draw.line([(pts[1][0], pts[1][1]), (pts[2][0], pts[2][1])], fill=color, width=2)
                if label:
                    draw.text((pts[1][0] + 6, pts[1][1] - 14), label, fill=color, font=font)

        elif kind == "text":
            x, y = float(ann["x"]), float(ann["y"])
            text = ann.get("text", label)
            if text:
                draw.text((x, y), text, fill=color, font=font)

    return out


def export_modified_dicom_bytes(
    file_path: str | Path,
    study_meta: dict[str, Any],
    annotations: list[dict[str, Any]] | None = None,
    adjustments: dict[str, Any] | None = None,
    burn_annotations: bool = True,
) -> bytes:
    """Create a modified DICOM file with updated tags and optional burned-in annotations."""
    ds = load_dicom(file_path)

    tag_map = {
        "patient_name": "PatientName",
        "patient_id": "PatientID",
        "patient_birth_date": "PatientBirthDate",
        "patient_sex": "PatientSex",
        "study_date": "StudyDate",
        "study_description": "StudyDescription",
        "referring_physician": "ReferringPhysicianName",
        "performing_physician": "PerformingPhysicianName",
        "institution_name": "InstitutionName",
        "accession_number": "AccessionNumber",
        "clinical_notes": "ImageComments",
    }
    for key, dicom_attr in tag_map.items():
        val = study_meta.get(key)
        if val is not None and val != "":
            setattr(ds, dicom_attr, str(val))

    if burn_annotations and (annotations or adjustments):
        adj = adjustments or {}
        img = render_frame_image(
            file_path,
            frame_index=0,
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
        img = draw_annotations_on_image(img, annotations or [])
        rgb_arr = np.array(img.convert("RGB"), dtype=np.uint8)
        ds.Rows, ds.Columns = rgb_arr.shape[0], rgb_arr.shape[1]
        ds.SamplesPerPixel = 3
        ds.PhotometricInterpretation = "RGB"
        ds.PlanarConfiguration = 0
        ds.BitsAllocated = 8
        ds.BitsStored = 8
        ds.HighBit = 7
        ds.PixelRepresentation = 0
        ds.NumberOfFrames = 1
        ds.PixelData = rgb_arr.tobytes()
        ds.file_meta.TransferSyntaxUID = pydicom.uid.ExplicitVRLittleEndian
        ds.SOPInstanceUID = pydicom.uid.generate_uid()
        ds.BurnedInAnnotation = "YES"

    buf = io.BytesIO()
    ds.save_as(buf, write_like_original=False)
    return buf.getvalue()


def export_study_pdf_bytes(
    study: dict[str, Any],
    instances: list[dict[str, Any]],
) -> bytes:
    """Generate a clinical ultrasound PDF report with patient info, notes, and annotated images."""
    buf = io.BytesIO()
    c = canvas.Canvas(buf, pagesize=A4)
    width, height = A4

    # Header
    c.setFillColorRGB(0.06, 0.09, 0.13)
    c.rect(0, height - 72, width, 72, fill=1, stroke=0)
    c.setFillColorRGB(0.0, 0.75, 0.95)
    c.setFont("Helvetica-Bold", 16)
    c.drawString(36, height - 36, "CliniView DICOM Web - Diagnostic Imaging Report")
    c.setFillColorRGB(0.85, 0.9, 0.95)
    c.setFont("Helvetica", 9)
    c.drawString(36, height - 54, f"Institution: {study.get('institution_name') or 'SIHDC Clinic'}   |   Modality: {study.get('modality', 'US')}")

    # Patient Info Box
    y = height - 98
    c.setFillColorRGB(0.1, 0.1, 0.1)
    c.setFont("Helvetica-Bold", 11)
    c.drawString(36, y, "Patient & Study Information")
    y -= 16
    c.setFont("Helvetica", 10)
    info_lines = [
        f"Patient Name: {study.get('patient_name', '-')}",
        f"Patient ID: {study.get('patient_id', '-')}    Sex: {study.get('patient_sex', '-')}    DOB: {study.get('patient_birth_date', '-')}",
        f"Study Date: {study.get('study_date', '-')}    Description: {study.get('study_description', '-')}",
        f"Referring Physician: {study.get('referring_physician', '-')}    Performing: {study.get('performing_physician', '-')}",
    ]
    for line in info_lines:
        c.drawString(36, y, line)
        y -= 14

    # Clinical Notes
    notes = (study.get("clinical_notes") or "").strip()
    if notes:
        y -= 6
        c.setFont("Helvetica-Bold", 11)
        c.drawString(36, y, "Doctor Findings / Notes")
        y -= 14
        c.setFont("Helvetica", 10)
        for line in notes.splitlines()[:8]:
            c.drawString(36, y, line[:100])
            y -= 13

    # Images (2 per row)
    y -= 16
    col_x = [36, width / 2 + 10]
    img_w = (width - 92) / 2
    img_h = 180
    col_idx = 0

    for inst in instances[:8]:
        try:
            adj = inst.get("adjustments", {})
            img = render_frame_image(
                inst["file_path"],
                frame_index=0,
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
            if y - img_h < 40:
                c.showPage()
                y = height - 40
                col_idx = 0
            c.drawImage(
                ImageReader(img),
                col_x[col_idx],
                y - img_h,
                width=img_w,
                height=img_h,
                preserveAspectRatio=True,
                anchor="c",
            )
            if col_idx == 1:
                col_idx = 0
                y -= img_h + 18
            else:
                col_idx = 1
        except Exception:
            continue

    c.save()
    return buf.getvalue()
