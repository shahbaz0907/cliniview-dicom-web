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


def _draw_patient_id_barcode(c: canvas.Canvas, x: float, y: float, patient_id: str, bar_height: float = 18.0, bar_width: float = 0.85) -> float:
    """Draw a Code128 barcode for Patient ID and return its width."""
    val = (patient_id or "").strip()
    if not val or val == "-":
        return 0.0
    try:
        from reportlab.graphics.barcode import code128
        bc = code128.Code128(val, barHeight=bar_height, barWidth=bar_width)
        bc.drawOn(c, x, y)
        return float(bc.width)
    except Exception:
        return 0.0


def _draw_aligned_text(c: canvas.Canvas, width: float, y: float, text: str, align: str = "left", margin: float = 42.0) -> None:
    if align == "center":
        c.drawCentredString(width / 2.0, y, text)
    elif align == "right":
        c.drawRightString(width - margin, y, text)
    else:
        c.drawString(margin, y, text)


def _draw_report_header(
    c: canvas.Canvas,
    width: float,
    height: float,
    study: dict[str, Any],
    include_header: bool = True,
    branding: dict[str, Any] | None = None,
    layout_cfg: dict[str, Any] | None = None,
) -> float:
    """Draw configurable clinical report header (no scan images) with matched logo height, barcode, and 6 patient layouts."""
    import base64
    import textwrap

    cfg = layout_cfg or {}
    header_mode = str(cfg.get("header_mode", "both")) if include_header else "none"
    header_align = str(cfg.get("header_align", "left"))
    show_header_line = bool(cfg.get("show_header_line", True))
    show_barcode = bool(cfg.get("show_barcode", True))
    patient_layout = str(cfg.get("patient_layout", "classic_split"))
    consultant_pos = str(cfg.get("consultant_position", "both"))
    consultant_align = str(cfg.get("consultant_align", "right"))

    doc_name = (study.get("performing_physician") or "").strip() or "Consultant Radiologist"
    inst_name = (
        ((branding or {}).get("company_name") or "").strip()
        or (study.get("institution_name") or "").strip()
        or "Medical Imaging Center"
    )
    sub_title = "CliniView DICOM Web  •  Diagnostic Imaging Report"

    y = height - 42
    margin = 42.0

    # --- 1. Header Banner (Logo + Name / Name Only / Logo Only / None) ---
    if header_mode != "none":
        logo_reader = None
        if header_mode in ("both", "logo_only"):
            logo_url = ((branding or {}).get("company_logo") or "").strip()
            if logo_url and "base64," in logo_url:
                try:
                    raw_logo = base64.b64decode(logo_url.split("base64,", 1)[1])
                    logo_reader = ImageReader(io.BytesIO(raw_logo))
                except Exception:
                    logo_reader = None

        logo_h = 26.0  # Matches 2-line name block height
        logo_w = 26.0
        gap = 8.0
        c.setFont("Helvetica-Bold", 13.5)
        name_w = c.stringWidth(inst_name, "Helvetica-Bold", 13.5)
        c.setFont("Helvetica-Bold", 9.0)
        sub_w = c.stringWidth(sub_title, "Helvetica-Bold", 9.0)
        text_block_w = max(name_w, sub_w)

        show_logo = (header_mode in ("both", "logo_only")) and logo_reader is not None
        show_name = header_mode in ("both", "name_only")

        total_w = (logo_w if show_logo else 0.0) + (gap if (show_logo and show_name) else 0.0) + (text_block_w if show_name else 0.0)
        if header_align == "center":
            start_x = (width - total_w) / 2.0
        elif header_align == "right":
            start_x = width - margin - total_w
        else:
            start_x = margin

        cur_x = start_x
        if show_logo:
            c.drawImage(
                logo_reader,
                cur_x,
                y - 17.0,
                width=logo_w,
                height=logo_h,
                preserveAspectRatio=True,
                mask="auto",
            )
            cur_x += logo_w + gap
        if show_name:
            c.setFillColorRGB(0.04, 0.32, 0.52)
            c.setFont("Helvetica-Bold", 13.5)
            c.drawString(cur_x, y, inst_name)
            c.setFillColorRGB(0.28, 0.35, 0.42)
            c.setFont("Helvetica-Bold", 9.0)
            c.drawString(cur_x, y - 13.0, sub_title)

        y -= 28.0
        if show_header_line:
            c.setStrokeColorRGB(0.15, 0.35, 0.55)
            c.setLineWidth(1.0)
            c.line(margin, y, width - margin, y)
            y -= 15.0
        else:
            y -= 10.0

    # --- 2. Top Consultant Doctor Block ---
    if consultant_pos in ("top", "both"):
        c.setFillColorRGB(0.08, 0.08, 0.08)
        c.setFont("Helvetica-Bold", 12.0)
        _draw_aligned_text(c, width, y, doc_name, consultant_align, margin)
        y -= 13.0
        c.setFont("Helvetica", 9.0)
        c.setFillColorRGB(0.25, 0.25, 0.25)
        _draw_aligned_text(c, width, y, f"M.D. Radiodiagnosis (Consultant Radiologist)  •  {inst_name}", consultant_align, margin)
        y -= 12.0
        if show_header_line:
            c.setStrokeColorRGB(0.2, 0.2, 0.2)
            c.setLineWidth(0.7)
            c.line(margin, y, width - margin, y)
        y -= 14.0

    # --- 3. Patient & Visit Details (6 Distinct Non-Overlapping Layouts) ---
    patient_name = (study.get("patient_name") or "UNKNOWN").replace("^", " ").strip().upper()
    patient_id = (study.get("patient_id") or "-").strip()
    dob = (study.get("patient_birth_date") or "-").strip()
    sex = (study.get("patient_sex") or "-").strip()
    visit_date = (study.get("study_date") or "-").strip()
    ref_doc = (study.get("referring_physician") or "-").replace("^", " ").strip()
    acc_no = (study.get("accession_number") or "-").strip()
    modality = (study.get("modality") or "US").strip()
    pname_lines = textwrap.wrap(patient_name, width=36) or [patient_name]

    c.setFillColorRGB(0.05, 0.05, 0.05)

    if patient_layout == "boxed_grid":
        box_h = 56.0 + max(0, len(pname_lines) - 1) * 12.0
        c.setStrokeColorRGB(0.65, 0.72, 0.80)
        c.setLineWidth(0.8)
        c.rect(margin, y - box_h + 10.0, width - 2 * margin, box_h, stroke=1, fill=0)
        c.line(width / 2.0 + 10.0, y - box_h + 10.0, width / 2.0 + 10.0, y + 10.0)
        py = y - 3.0
        c.setFont("Helvetica-Bold", 10.0)
        for ln in pname_lines:
            c.drawString(margin + 8, py, ln)
            py -= 12.0
        c.setFont("Helvetica", 9.0)
        c.drawString(margin + 8, py, f"Patient ID: {patient_id}   |   Ref #: {acc_no}")
        c.drawString(margin + 8, py - 13.0, f"DOB: {dob}   |   Sex: {sex}")
        rx = width / 2.0 + 18.0
        c.drawString(rx, y - 3.0, f"Visit Date: {visit_date}   |   Modality: {modality}")
        c.drawString(rx, y - 16.0, f"Ref. Doctor: {ref_doc[:34]}")
        if show_barcode:
            _draw_patient_id_barcode(c, rx, y - box_h + 14.0, patient_id, bar_height=16.0, bar_width=0.75)
        y -= (box_h + 8.0)

    elif patient_layout == "compact_banner":
        box_h = 46.0 + max(0, len(pname_lines) - 1) * 12.0
        c.setFillColorRGB(0.94, 0.96, 0.98)
        c.setStrokeColorRGB(0.75, 0.82, 0.88)
        c.rect(margin, y - box_h + 10.0, width - 2 * margin, box_h, stroke=1, fill=1)
        c.setFillColorRGB(0.05, 0.05, 0.05)
        py = y - 4.0
        c.setFont("Helvetica-Bold", 10.5)
        for ln in pname_lines:
            c.drawString(margin + 8, py, ln)
            py -= 12.0
        c.setFont("Helvetica", 9.0)
        c.drawString(margin + 8, py, f"ID: {patient_id}  |  DOB: {dob}  |  Sex: {sex}  |  Modality: {modality}  |  Date: {visit_date}")
        if show_barcode:
            _draw_patient_id_barcode(c, width - margin - 130.0, y - box_h + 15.0, patient_id, bar_height=18.0, bar_width=0.75)
        y -= (box_h + 10.0)

    elif patient_layout == "stacked_cards":
        card_w = (width - 2 * margin - 12.0) / 2.0
        card_h = 54.0 + max(0, len(pname_lines) - 1) * 12.0
        c.setStrokeColorRGB(0.7, 0.76, 0.82)
        c.rect(margin, y - card_h + 10.0, card_w, card_h, stroke=1, fill=0)
        c.rect(margin + card_w + 12.0, y - card_h + 10.0, card_w, card_h, stroke=1, fill=0)
        py = y - 4.0
        c.setFont("Helvetica-Bold", 10.0)
        for ln in pname_lines:
            c.drawString(margin + 8, py, ln)
            py -= 12.0
        c.setFont("Helvetica", 9.0)
        c.drawString(margin + 8, py, f"ID: {patient_id}  |  DOB: {dob}  |  Sex: {sex}")
        rx = margin + card_w + 20.0
        c.drawString(rx, y - 4.0, f"Visit Date: {visit_date}  |  Modality: {modality}")
        c.drawString(rx, y - 17.0, f"Ref #: {acc_no}  |  Ref. Doc: {ref_doc[:24]}")
        if show_barcode:
            _draw_patient_id_barcode(c, rx, y - card_h + 14.0, patient_id, bar_height=16.0, bar_width=0.72)
        y -= (card_h + 8.0)

    elif patient_layout == "minimal_clean":
        py = y
        c.setFont("Helvetica-Bold", 10.5)
        for ln in pname_lines:
            c.drawString(margin, py, ln)
            py -= 13.0
        c.setFont("Helvetica", 9.0)
        c.drawString(margin, py, f"Patient ID: {patient_id}   •   DOB: {dob}   •   Sex: {sex}   •   Visit Date: {visit_date}   •   Modality: {modality}")
        if show_barcode:
            _draw_patient_id_barcode(c, width - margin - 125.0, py + 10.0, patient_id, bar_height=16.0, bar_width=0.72)
        y = py - 12.0
        c.setStrokeColorRGB(0.25, 0.25, 0.25)
        c.line(margin, y, width - margin, y)
        y -= 16.0

    elif patient_layout == "barcode_right":
        py = y
        c.setFont("Helvetica-Bold", 10.5)
        for ln in pname_lines:
            c.drawString(margin, py, ln)
            py -= 13.0
        c.setFont("Helvetica", 9.0)
        c.drawString(margin, py, f"Patient ID: [{patient_id}]   |   DOB: {dob}   |   Sex: {sex}")
        py -= 13.0
        c.drawString(margin, py, f"Visit Date: {visit_date}   |   Modality: {modality}   |   Ref. Doc: {ref_doc[:28]}")
        if show_barcode:
            _draw_patient_id_barcode(c, width - margin - 140.0, py + 4.0, patient_id, bar_height=26.0, bar_width=0.85)
        y = py - 10.0
        c.setStrokeColorRGB(0.2, 0.2, 0.2)
        c.line(margin, y, width - margin, y)
        y -= 16.0

    else:
        # classic_split (default — wrapped patient name so it never overlaps DOB/Sex)
        py = y
        c.setFont("Helvetica-Bold", 10.5)
        for idx, ln in enumerate(pname_lines):
            c.drawString(margin, py, ln)
            if idx == 0:
                c.setFont("Helvetica", 9.5)
                c.drawRightString(width - margin, py, f"Visit Date: {visit_date}   |   DOB: {dob}  |  Sex: {sex}")
                c.setFont("Helvetica-Bold", 10.5)
            py -= 13.0
        c.setFont("Helvetica", 9.5)
        c.drawString(margin, py, f"Patient ID: [{patient_id}]   |   Ref #: {acc_no}")
        c.drawRightString(width - margin, py, f"Modality: {modality}   |   Ext. Ref. Doctor: {ref_doc[:28]}")
        if show_barcode:
            py -= 22.0
            _draw_patient_id_barcode(c, margin, py, patient_id, bar_height=16.0, bar_width=0.8)
        y = py - 10.0
        c.setStrokeColorRGB(0.15, 0.15, 0.15)
        c.line(margin, y, width - margin, y)
        y -= 18.0

    return y


def export_study_pdf_bytes(
    study: dict[str, Any],
    instances: list[dict[str, Any]] | None = None,
    include_header: bool = True,
    branding: dict[str, Any] | None = None,
    layout_cfg: dict[str, Any] | None = None,
) -> bytes:
    """Generate a clinical radiology PDF report (text-only, no X-ray/US images)."""
    import textwrap

    cfg = layout_cfg or {}
    consultant_pos = str(cfg.get("consultant_position", "both"))
    consultant_align = str(cfg.get("consultant_align", "right"))

    buf = io.BytesIO()
    c = canvas.Canvas(buf, pagesize=A4)
    width, height = A4

    y = _draw_report_header(
        c, width, height, study,
        include_header=include_header,
        branding=branding,
        layout_cfg=cfg,
    )

    notes_raw = (study.get("clinical_notes") or "").strip()
    lines = notes_raw.splitlines() if notes_raw else []
    report_title = (study.get("study_description") or "").strip().upper()

    # If the first line of clinical notes looks like a short heading (e.g. X RAY CHEST PA VIEW), use it as report title
    body_lines = lines
    if lines and len(lines[0].strip()) <= 65 and lines[0].strip().isupper():
        report_title = lines[0].strip()
        body_lines = lines[1:]
    if not report_title:
        report_title = f"{study.get('modality', 'IMAGING')} RADIOLOGY REPORT"

    # Underlined Bold Report Title
    c.setFont("Helvetica-Bold", 11.5)
    c.setFillColorRGB(0.05, 0.05, 0.05)
    c.drawString(42, y, report_title)
    title_w = c.stringWidth(report_title, "Helvetica-Bold", 11.5)
    c.setLineWidth(0.8)
    c.line(42, y - 2, 42 + title_w, y - 2)
    y -= 24

    # Findings Body
    if not body_lines:
        body_lines = ["No clinical findings entered."]

    for raw_line in body_lines:
        stripped = raw_line.strip()
        if not stripped:
            y -= 10
            continue
        is_heading = stripped.endswith(":") or (stripped.isupper() and len(stripped) < 40)
        font_name = "Helvetica-Bold" if is_heading else "Helvetica"
        c.setFont(font_name, 10.5)
        for wrapped in textwrap.wrap(stripped, width=88):
            if y < 95:
                c.showPage()
                y = _draw_report_header(
                    c, width, height, study,
                    include_header=include_header,
                    branding=branding,
                    layout_cfg=cfg,
                )
                c.setFont(font_name, 10.5)
            c.drawString(42, y, wrapped)
            y -= 15

    # Footer Signature (aligned left / center / right as configured)
    footer_y = max(58, min(y - 36, 130))
    if y < 95:
        c.showPage()
        footer_y = height - 120
    c.setFont("Helvetica-Bold", 10)
    if consultant_align != "left":
        c.drawString(42, footer_y, "Thanks for Ref.,")

    if consultant_pos in ("bottom", "both"):
        if consultant_align == "left":
            sig_x0, sig_x1 = 42.0, 200.0
        elif consultant_align == "center":
            sig_x0, sig_x1 = width / 2.0 - 80.0, width / 2.0 + 80.0
        else:
            sig_x0, sig_x1 = width - 200.0, width - 42.0
        c.setLineWidth(0.8)
        c.line(sig_x0, footer_y + 12, sig_x1, footer_y + 12)
        c.setFont("Helvetica", 9.5)
        c.drawCentredString((sig_x0 + sig_x1) / 2.0, footer_y, "Radiologist")
        doc_name = (study.get("performing_physician") or "").strip()
        if doc_name:
            c.drawCentredString((sig_x0 + sig_x1) / 2.0, footer_y - 13, doc_name)

    c.save()
    return buf.getvalue()


_MPR_VOLUME_CACHE: dict[str, dict[str, Any]] = {}


def _get_or_build_mpr_volume(study_uid: str, instances: list[dict[str, Any]]) -> dict[str, Any] | None:
    """Stack multi-slice CT/MRI instances into a sorted 3D numpy volume (Z, Y, X) for MPR."""
    cached = _MPR_VOLUME_CACHE.get(study_uid)
    if cached and cached.get("count") == len(instances):
        return cached

    slices_info = []
    for idx, inst in enumerate(instances):
        fp = Path(inst.get("file_path") or "")
        if not fp.exists():
            continue
        try:
            ds = pydicom.dcmread(str(fp), force=True)
            arr = ds.pixel_array
            if arr.ndim == 3 and arr.shape[-1] in (3, 4):
                arr = np.mean(arr[..., :3], axis=-1)
            elif arr.ndim == 3:
                arr = arr[0]
            arr = arr.astype(np.float32)
            slope = float(getattr(ds, "RescaleSlope", 1.0) or 1.0)
            intercept = float(getattr(ds, "RescaleIntercept", 0.0) or 0.0)
            arr = arr * slope + intercept

            z_pos = None
            ipp = getattr(ds, "ImagePositionPatient", None)
            if ipp is not None and len(ipp) >= 3:
                try:
                    z_pos = float(ipp[2])
                except Exception:
                    z_pos = None
            if z_pos is None:
                try:
                    z_pos = float(getattr(ds, "SliceLocation"))
                except Exception:
                    z_pos = float(getattr(ds, "InstanceNumber", idx + 1) or (idx + 1))

            thickness = float(getattr(ds, "SliceThickness", 1.0) or 1.0)
            px_sp = getattr(ds, "PixelSpacing", None)
            dy = float(px_sp[0]) if px_sp and len(px_sp) >= 2 else 1.0
            dx = float(px_sp[1]) if px_sp and len(px_sp) >= 2 else 1.0
            wc, ww = None, None
            try:
                wc_val = getattr(ds, "WindowCenter", None)
                ww_val = getattr(ds, "WindowWidth", None)
                if wc_val is not None and ww_val is not None:
                    wc = float(wc_val[0] if hasattr(wc_val, "__getitem__") and not isinstance(wc_val, str) else wc_val)
                    ww = float(ww_val[0] if hasattr(ww_val, "__getitem__") and not isinstance(ww_val, str) else ww_val)
            except Exception:
                pass
            slices_info.append((z_pos, int(getattr(ds, "InstanceNumber", idx + 1) or (idx + 1)), arr, thickness, dy, dx, wc, ww))
        except Exception:
            continue

    if len(slices_info) < 3:
        return None

    slices_info.sort(key=lambda x: (-x[0], x[1]))
    base_h, base_w = slices_info[0][2].shape
    aligned = [s[2] for s in slices_info if s[2].shape == (base_h, base_w)]
    if len(aligned) < 3:
        return None

    vol = np.stack(aligned, axis=0)  # (Z, Y, X)
    zs = [s[0] for s in slices_info]
    dz = abs(zs[0] - zs[-1]) / max(1, len(zs) - 1) if len(zs) > 1 else slices_info[0][3]
    if dz <= 0.05:
        dz = slices_info[0][3] or 1.5
    dy, dx = slices_info[0][4], slices_info[0][5]

    if len(_MPR_VOLUME_CACHE) >= 4:
        _MPR_VOLUME_CACHE.pop(next(iter(_MPR_VOLUME_CACHE)))

    result = {
        "count": len(instances),
        "vol": vol,
        "dz": dz,
        "dy": dy,
        "dx": dx,
        "wc": slices_info[0][6],
        "ww": slices_info[0][7],
        "slice_locations": zs[: len(aligned)],
        "thickness": slices_info[0][3],
    }
    _MPR_VOLUME_CACHE[study_uid] = result
    return result


def get_mpr_info(study_uid: str, instances: list[dict[str, Any]]) -> dict[str, Any]:
    v = _get_or_build_mpr_volume(study_uid, instances)
    if not v:
        return {"available": False, "reason": "Requires at least 3 CT/MRI slices with matching dimensions."}
    z, y, x = v["vol"].shape
    return {
        "available": True,
        "dims": {"z": int(z), "y": int(y), "x": int(x)},
        "spacing": {"dz": round(v["dz"], 3), "dy": round(v["dy"], 3), "dx": round(v["dx"], 3)},
        "wc": v["wc"],
        "ww": v["ww"],
        "thickness": v["thickness"],
    }


def render_mpr_slice_png(
    study_uid: str,
    instances: list[dict[str, Any]],
    plane: str = "axial",
    index: int = 0,
    wc: float | None = None,
    ww: float | None = None,
) -> bytes:
    v = _get_or_build_mpr_volume(study_uid, instances)
    if not v:
        raise ValueError("MPR volume not available for this study.")
    vol = v["vol"]
    z, y, x = vol.shape

    if plane == "sagittal":
        idx = max(0, min(x - 1, int(index)))
        sl = vol[:, :, idx]
        target_aspect = v["dz"] / max(0.05, v["dy"])
    elif plane == "coronal":
        idx = max(0, min(y - 1, int(index)))
        sl = vol[:, idx, :]
        target_aspect = v["dz"] / max(0.05, v["dx"])
    else:
        idx = max(0, min(z - 1, int(index)))
        sl = vol[idx, :, :]
        target_aspect = 1.0

    use_wc = wc if wc is not None else (v["wc"] if v["wc"] is not None else float(np.percentile(sl, 50)))
    use_ww = ww if (ww is not None and ww > 0) else (v["ww"] if (v["ww"] and v["ww"] > 0) else max(1.0, float(np.percentile(sl, 99) - np.percentile(sl, 1))))

    low = use_wc - use_ww / 2.0
    high = use_wc + use_ww / 2.0
    norm = np.clip((sl - low) / max(1e-5, high - low), 0.0, 1.0)
    u8 = (norm * 255.0).astype(np.uint8)
    img = Image.fromarray(u8, mode="L").convert("RGB")

    if plane in ("sagittal", "coronal") and target_aspect > 0:
        new_h = max(64, min(1200, int(round(img.height * target_aspect))))
        img = img.resize((img.width, new_h), Image.Resampling.BILINEAR)

    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


def export_picture_slides_pdf_bytes(
    study: dict[str, Any],
    instances: list[dict[str, Any]],
    cols: int = 2,
    rows: int = 3,
) -> bytes:
    """Generate a Picture Slides PDF arranging annotated images in a configurable grid (max 4 columns)."""
    cols = max(1, min(int(cols), 4))
    rows = max(1, min(int(rows), 6))

    buf = io.BytesIO()
    c = canvas.Canvas(buf, pagesize=A4)
    width, height = A4

    margin_x = 28
    top_header_h = 46
    margin_bottom = 24
    gap = 10

    cell_w = (width - 2 * margin_x - gap * (cols - 1)) / cols
    cell_h = (height - top_header_h - margin_bottom - gap * (rows - 1) - 16) / rows

    def draw_slide_header():
        c.setFillColorRGB(0.08, 0.12, 0.17)
        c.rect(0, height - top_header_h, width, top_header_h, fill=1, stroke=0)
        c.setFillColorRGB(1, 1, 1)
        c.setFont("Helvetica-Bold", 11)
        pname = (study.get("patient_name") or "Unknown").replace("^", " ").strip()
        c.drawString(margin_x, height - 20, f"{pname}  (ID: {study.get('patient_id') or '-'})")
        c.setFont("Helvetica", 8.5)
        c.setFillColorRGB(0.75, 0.85, 0.95)
        c.drawString(
            margin_x,
            height - 34,
            f"Hospital: {study.get('institution_name') or '-'}  |  Date: {study.get('study_date') or '-'}  |  Modality: {study.get('modality') or '-'}",
        )

    draw_slide_header()
    per_page = cols * rows
    idx_on_page = 0

    for inst in instances:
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

            if idx_on_page >= per_page:
                c.showPage()
                draw_slide_header()
                idx_on_page = 0

            r_i = idx_on_page // cols
            c_i = idx_on_page % cols
            x = margin_x + c_i * (cell_w + gap)
            y = height - top_header_h - 14 - (r_i + 1) * cell_h - r_i * gap

            c.setFillColorRGB(0, 0, 0)
            c.rect(x, y, cell_w, cell_h, fill=1, stroke=0)
            c.drawImage(
                ImageReader(img),
                x + 2,
                y + 2,
                width=cell_w - 4,
                height=cell_h - 4,
                preserveAspectRatio=True,
                anchor="c",
            )
            idx_on_page += 1
        except Exception:
            continue

    c.save()
    return buf.getvalue()


_MPR_VOLUME_CACHE: dict[str, dict[str, Any]] = {}


def _get_or_build_mpr_volume(study_uid: str, instances: list[dict[str, Any]]) -> dict[str, Any] | None:
    """Stack multi-slice CT/MRI instances into a sorted 3D numpy volume (Z, Y, X) for MPR."""
    cached = _MPR_VOLUME_CACHE.get(study_uid)
    if cached and cached.get("count") == len(instances):
        return cached

    slices_info = []
    for idx, inst in enumerate(instances):
        fp = Path(inst.get("file_path") or "")
        if not fp.exists():
            continue
        try:
            ds = pydicom.dcmread(str(fp), force=True)
            arr = ds.pixel_array
            if arr.ndim == 3 and arr.shape[-1] in (3, 4):
                arr = np.mean(arr[..., :3], axis=-1)
            elif arr.ndim == 3:
                arr = arr[0]
            arr = arr.astype(np.float32)
            slope = float(getattr(ds, "RescaleSlope", 1.0) or 1.0)
            intercept = float(getattr(ds, "RescaleIntercept", 0.0) or 0.0)
            arr = arr * slope + intercept

            z_pos = None
            ipp = getattr(ds, "ImagePositionPatient", None)
            if ipp is not None and len(ipp) >= 3:
                try:
                    z_pos = float(ipp[2])
                except Exception:
                    z_pos = None
            if z_pos is None:
                try:
                    z_pos = float(getattr(ds, "SliceLocation"))
                except Exception:
                    z_pos = float(getattr(ds, "InstanceNumber", idx + 1) or (idx + 1))

            thickness = float(getattr(ds, "SliceThickness", 1.0) or 1.0)
            px_sp = getattr(ds, "PixelSpacing", None)
            dy = float(px_sp[0]) if px_sp and len(px_sp) >= 2 else 1.0
            dx = float(px_sp[1]) if px_sp and len(px_sp) >= 2 else 1.0
            wc, ww = None, None
            try:
                wc_val = getattr(ds, "WindowCenter", None)
                ww_val = getattr(ds, "WindowWidth", None)
                if wc_val is not None and ww_val is not None:
                    wc = float(wc_val[0] if hasattr(wc_val, "__getitem__") and not isinstance(wc_val, str) else wc_val)
                    ww = float(ww_val[0] if hasattr(ww_val, "__getitem__") and not isinstance(ww_val, str) else ww_val)
            except Exception:
                pass
            slices_info.append((z_pos, int(getattr(ds, "InstanceNumber", idx + 1) or (idx + 1)), arr, thickness, dy, dx, wc, ww))
        except Exception:
            continue

    if len(slices_info) < 3:
        return None

    slices_info.sort(key=lambda x: (-x[0], x[1]))
    base_h, base_w = slices_info[0][2].shape
    aligned = [s[2] for s in slices_info if s[2].shape == (base_h, base_w)]
    if len(aligned) < 3:
        return None

    vol = np.stack(aligned, axis=0)  # (Z, Y, X)
    zs = [s[0] for s in slices_info]
    dz = abs(zs[0] - zs[-1]) / max(1, len(zs) - 1) if len(zs) > 1 else slices_info[0][3]
    if dz <= 0.05:
        dz = slices_info[0][3] or 1.5
    dy, dx = slices_info[0][4], slices_info[0][5]

    if len(_MPR_VOLUME_CACHE) >= 4:
        _MPR_VOLUME_CACHE.pop(next(iter(_MPR_VOLUME_CACHE)))

    result = {
        "count": len(instances),
        "vol": vol,
        "dz": dz,
        "dy": dy,
        "dx": dx,
        "wc": slices_info[0][6],
        "ww": slices_info[0][7],
        "slice_locations": zs[: len(aligned)],
        "thickness": slices_info[0][3],
    }
    _MPR_VOLUME_CACHE[study_uid] = result
    return result


def get_mpr_info(study_uid: str, instances: list[dict[str, Any]]) -> dict[str, Any]:
    v = _get_or_build_mpr_volume(study_uid, instances)
    if not v:
        return {"available": False, "reason": "Requires at least 3 CT/MRI slices with matching dimensions."}
    z, y, x = v["vol"].shape
    return {
        "available": True,
        "dims": {"z": int(z), "y": int(y), "x": int(x)},
        "spacing": {"dz": round(v["dz"], 3), "dy": round(v["dy"], 3), "dx": round(v["dx"], 3)},
        "wc": v["wc"],
        "ww": v["ww"],
        "thickness": v["thickness"],
    }


def render_mpr_slice_png(
    study_uid: str,
    instances: list[dict[str, Any]],
    plane: str = "axial",
    index: int = 0,
    wc: float | None = None,
    ww: float | None = None,
) -> bytes:
    v = _get_or_build_mpr_volume(study_uid, instances)
    if not v:
        raise ValueError("MPR volume not available for this study.")
    vol = v["vol"]
    z, y, x = vol.shape

    if plane == "sagittal":
        idx = max(0, min(x - 1, int(index)))
        sl = vol[:, :, idx]
        target_aspect = v["dz"] / max(0.05, v["dy"])
    elif plane == "coronal":
        idx = max(0, min(y - 1, int(index)))
        sl = vol[:, idx, :]
        target_aspect = v["dz"] / max(0.05, v["dx"])
    else:
        idx = max(0, min(z - 1, int(index)))
        sl = vol[idx, :, :]
        target_aspect = 1.0

    use_wc = wc if wc is not None else (v["wc"] if v["wc"] is not None else float(np.percentile(sl, 50)))
    use_ww = ww if (ww is not None and ww > 0) else (v["ww"] if (v["ww"] and v["ww"] > 0) else max(1.0, float(np.percentile(sl, 99) - np.percentile(sl, 1))))

    low = use_wc - use_ww / 2.0
    high = use_wc + use_ww / 2.0
    norm = np.clip((sl - low) / max(1e-5, high - low), 0.0, 1.0)
    u8 = (norm * 255.0).astype(np.uint8)
    img = Image.fromarray(u8, mode="L").convert("RGB")

    if plane in ("sagittal", "coronal") and target_aspect > 0:
        new_h = max(64, min(1200, int(round(img.height * target_aspect))))
        img = img.resize((img.width, new_h), Image.Resampling.BILINEAR)

    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()
