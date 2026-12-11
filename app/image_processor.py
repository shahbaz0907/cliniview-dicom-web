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


def _draw_report_header(
    c: canvas.Canvas,
    width: float,
    height: float,
    study: dict[str, Any],
    include_header: bool = True,
    branding: dict[str, Any] | None = None,
) -> float:
    """Draw clinical report header (no scan images). Optionally includes hospital logo & CliniView header."""
    import base64

    doc_name = (study.get("performing_physician") or "").strip() or "Consultant Radiologist"
    inst_name = (
        ((branding or {}).get("company_name") or "").strip()
        or (study.get("institution_name") or "").strip()
        or "Medical Imaging Center"
    )

    y = height - 44
    if include_header:
        text_x = 42
        logo_url = ((branding or {}).get("company_logo") or "").strip()
        if logo_url and "base64," in logo_url:
            try:
                raw_logo = base64.b64decode(logo_url.split("base64,", 1)[1])
                logo_reader = ImageReader(io.BytesIO(raw_logo))
                c.drawImage(
                    logo_reader,
                    42,
                    y - 30,
                    width=40,
                    height=40,
                    preserveAspectRatio=True,
                    mask="auto",
                )
                text_x = 90
            except Exception:
                pass
        c.setFillColorRGB(0.04, 0.32, 0.52)
        c.setFont("Helvetica-Bold", 14)
        c.drawString(text_x, y, inst_name)
        c.setFillColorRGB(0.28, 0.35, 0.42)
        c.setFont("Helvetica-Bold", 9.5)
        c.drawString(text_x, y - 14, "CliniView DICOM Web  •  Diagnostic Imaging Report")
        y -= 36
        c.setStrokeColorRGB(0.15, 0.35, 0.55)
        c.setLineWidth(1.0)
        c.line(42, y, width - 42, y)
        y -= 16

    c.setFillColorRGB(0.08, 0.08, 0.08)
    c.setFont("Helvetica-Bold", 13)
    c.drawString(42, y, doc_name)
    y -= 14
    c.setFont("Helvetica", 9.5)
    c.setFillColorRGB(0.25, 0.25, 0.25)
    c.drawString(42, y, f"M.D. Radiodiagnosis (Consultant Radiologist)  •  {inst_name}")

    y -= 16
    c.setStrokeColorRGB(0.15, 0.15, 0.15)
    c.setLineWidth(1.0)
    c.line(42, y, width - 42, y)

    # Patient & Visit Details
    y -= 18
    patient_name = (study.get("patient_name") or "UNKNOWN").replace("^", " ").strip().upper()
    patient_id = (study.get("patient_id") or "-").strip()
    dob = (study.get("patient_birth_date") or "-").strip()
    sex = (study.get("patient_sex") or "-").strip()
    visit_date = (study.get("study_date") or "-").strip()
    ref_doc = (study.get("referring_physician") or "-").replace("^", " ").strip()
    acc_no = (study.get("accession_number") or "-").strip()
    modality = (study.get("modality") or "US").strip()

    c.setFillColorRGB(0.05, 0.05, 0.05)
    c.setFont("Helvetica-Bold", 10.5)
    c.drawString(42, y, patient_name)
    c.setFont("Helvetica", 9.5)
    c.drawString(280, y, f"DOB: {dob}  |  Sex: {sex}")
    c.drawRightString(width - 42, y, f"Visit Date: {visit_date}")

    y -= 15
    c.drawString(42, y, f"Patient ID: [{patient_id}]   |   Ref #: {acc_no}")
    c.drawRightString(width - 42, y, f"Modality: {modality}   |   Ext. Ref. Doctor: {ref_doc}")

    y -= 10
    c.line(42, y, width - 42, y)
    return y - 24


def export_study_pdf_bytes(
    study: dict[str, Any],
    instances: list[dict[str, Any]] | None = None,
    include_header: bool = True,
    branding: dict[str, Any] | None = None,
) -> bytes:
    """Generate a clinical radiology PDF report (text-only, no X-ray/US images)."""
    import textwrap

    buf = io.BytesIO()
    c = canvas.Canvas(buf, pagesize=A4)
    width, height = A4

    y = _draw_report_header(c, width, height, study, include_header=include_header, branding=branding)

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
                y = _draw_report_header(c, width, height, study, include_header=include_header, branding=branding)
                c.setFont(font_name, 10.5)
            c.drawString(42, y, wrapped)
            y -= 15

    # Footer Signature
    footer_y = max(58, min(y - 36, 130))
    if y < 95:
        c.showPage()
        footer_y = height - 120
    c.setFont("Helvetica-Bold", 10)
    c.drawString(42, footer_y, "Thanks for Ref.,")
    sig_x = width - 200
    c.setLineWidth(0.8)
    c.line(sig_x, footer_y + 12, width - 42, footer_y + 12)
    c.setFont("Helvetica", 9.5)
    c.drawCentredString((sig_x + width - 42) / 2, footer_y, "Radiologist")
    doc_name = (study.get("performing_physician") or "").strip()
    if doc_name:
        c.drawCentredString((sig_x + width - 42) / 2, footer_y - 13, doc_name)

    c.save()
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
