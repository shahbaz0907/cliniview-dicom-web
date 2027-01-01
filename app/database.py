from __future__ import annotations

import json
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from app.config import DATABASES_DIR, DB_FILE_PATH, get_active_db_path, set_active_db_path


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def init_db() -> None:
    with get_conn() as conn:
        conn.executescript(
            """
            PRAGMA journal_mode=WAL;
            PRAGMA foreign_keys=ON;

            CREATE TABLE IF NOT EXISTS studies (
                study_instance_uid TEXT PRIMARY KEY,
                patient_name TEXT DEFAULT '',
                patient_id TEXT DEFAULT '',
                patient_birth_date TEXT DEFAULT '',
                patient_sex TEXT DEFAULT '',
                study_date TEXT DEFAULT '',
                study_time TEXT DEFAULT '',
                study_description TEXT DEFAULT '',
                referring_physician TEXT DEFAULT '',
                performing_physician TEXT DEFAULT '',
                institution_name TEXT DEFAULT '',
                accession_number TEXT DEFAULT '',
                modality TEXT DEFAULT 'US',
                calling_ae_title TEXT DEFAULT '',
                source_ip TEXT DEFAULT '',
                clinical_notes TEXT DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS series (
                series_instance_uid TEXT PRIMARY KEY,
                study_instance_uid TEXT NOT NULL,
                series_number TEXT DEFAULT '',
                series_description TEXT DEFAULT '',
                modality TEXT DEFAULT 'US',
                created_at TEXT NOT NULL,
                FOREIGN KEY (study_instance_uid) REFERENCES studies(study_instance_uid) ON DELETE CASCADE
            );

            CREATE TABLE IF NOT EXISTS instances (
                sop_instance_uid TEXT PRIMARY KEY,
                series_instance_uid TEXT NOT NULL,
                study_instance_uid TEXT NOT NULL,
                sop_class_uid TEXT DEFAULT '',
                instance_number INTEGER DEFAULT 1,
                file_path TEXT NOT NULL,
                rows INTEGER DEFAULT 0,
                columns INTEGER DEFAULT 0,
                number_of_frames INTEGER DEFAULT 1,
                pixel_spacing_x REAL DEFAULT 0.0,
                pixel_spacing_y REAL DEFAULT 0.0,
                photometric_interpretation TEXT DEFAULT '',
                window_center REAL DEFAULT 128.0,
                window_width REAL DEFAULT 256.0,
                annotations_json TEXT DEFAULT '[]',
                adjustments_json TEXT DEFAULT '{}',
                is_modified INTEGER DEFAULT 0,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                FOREIGN KEY (series_instance_uid) REFERENCES series(series_instance_uid) ON DELETE CASCADE,
                FOREIGN KEY (study_instance_uid) REFERENCES studies(study_instance_uid) ON DELETE CASCADE
            );

            CREATE TABLE IF NOT EXISTS dicom_logs (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                timestamp TEXT NOT NULL,
                event_type TEXT NOT NULL,
                remote_ae TEXT DEFAULT '',
                remote_ip TEXT DEFAULT '',
                status TEXT NOT NULL,
                message TEXT DEFAULT ''
            );

            CREATE TABLE IF NOT EXISTS users (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                username TEXT UNIQUE NOT NULL,
                full_name TEXT DEFAULT '',
                password_hash TEXT NOT NULL,
                screens_json TEXT NOT NULL,
                rights_json TEXT NOT NULL,
                is_admin INTEGER DEFAULT 0,
                is_active INTEGER DEFAULT 1,
                tutorial_skipped INTEGER DEFAULT 0,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS sessions (
                token TEXT PRIMARY KEY,
                user_id INTEGER NOT NULL,
                ip_address TEXT DEFAULT '',
                created_at TEXT NOT NULL,
                expires_at TEXT NOT NULL,
                FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE
            );

            CREATE TABLE IF NOT EXISTS auth_logs (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                timestamp TEXT NOT NULL,
                username TEXT NOT NULL,
                action TEXT NOT NULL,
                ip_address TEXT DEFAULT '',
                details TEXT DEFAULT ''
            );

            CREATE TABLE IF NOT EXISTS odoo_api_keys (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                label TEXT NOT NULL,
                key_prefix TEXT NOT NULL,
                key_hash TEXT UNIQUE NOT NULL,
                is_active INTEGER DEFAULT 1,
                created_at TEXT NOT NULL,
                last_used_at TEXT DEFAULT ''
            );

            CREATE TABLE IF NOT EXISTS app_settings (
                key TEXT PRIMARY KEY,
                value TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS diagnosis_masters (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                name TEXT NOT NULL,
                modality_type TEXT DEFAULT 'CR',
                template_text TEXT NOT NULL,
                is_active INTEGER DEFAULT 1,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS db_manager_security_logs (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                timestamp TEXT NOT NULL,
                event TEXT NOT NULL,
                ip_address TEXT DEFAULT '',
                details TEXT DEFAULT ''
            );

            CREATE TRIGGER IF NOT EXISTS trg_dbm_sec_logs_no_update
            BEFORE UPDATE ON db_manager_security_logs
            BEGIN
                SELECT RAISE(ABORT, 'DB Manager security logs are immutable and cannot be updated');
            END;

            CREATE TRIGGER IF NOT EXISTS trg_dbm_sec_logs_no_delete
            BEFORE DELETE ON db_manager_security_logs
            BEGIN
                SELECT RAISE(ABORT, 'DB Manager security logs are immutable and cannot be deleted');
            END;
            """
        )
        cols = [r["name"] for r in conn.execute("PRAGMA table_info(users)").fetchall()]
        if "tutorial_skipped" not in cols:
            conn.execute("ALTER TABLE users ADD COLUMN tutorial_skipped INTEGER DEFAULT 0")
        cnt = conn.execute("SELECT COUNT(*) AS c FROM diagnosis_masters").fetchone()["c"]
        if cnt == 0:
            now = _utc_now()
            conn.execute(
                """
                INSERT INTO diagnosis_masters (name, modality_type, template_text, is_active, created_at, updated_at)
                VALUES (?, ?, ?, 1, ?, ?)
                """,
                (
                    "COPD",
                    "CR",
                    "X RAY CHEST PA VIEW\n\n"
                    "Prominent bronchovascular markings are seen in both lungs.\n"
                    "Emphysematous both lungs with flattened domes of diaphragm.\n"
                    "Both costophrenic sinuses are normal.\n"
                    "Cardiac size is within normal limit.\n"
                    "Normal bony thorax.\n\n"
                    "IMPRESSION:\nCOPD.",
                    now,
                    now,
                ),
            )

        # Auto-seed Odoo / bundled diagnosis masters (non-overwriting: only inserts missing names)
        try:
            import csv
            from app.config import BASE_DIR

            seed_csv = BASE_DIR / "data" / "default_diagnosis_masters.csv"
            if seed_csv.exists():
                existing = {
                    str(r["name"] or "").strip().lower()
                    for r in conn.execute("SELECT name FROM diagnosis_masters").fetchall()
                }
                now_seed = _utc_now()
                with seed_csv.open("r", encoding="utf-8-sig", newline="") as sf:
                    reader = csv.DictReader(sf)
                    for row in reader:
                        nm = str(row.get("Diagnosis Name") or "").strip()
                        if not nm or nm.lower() in existing:
                            continue
                        mod = str(row.get("Modality") or "ALL").strip().upper() or "ALL"
                        tpl = str(row.get("Template") or nm)
                        act = 1 if str(row.get("Active") or "1").strip() in ("1", "True", "true", "yes") else 0
                        conn.execute(
                            """
                            INSERT INTO diagnosis_masters (name, modality_type, template_text, is_active, created_at, updated_at)
                            VALUES (?, ?, ?, ?, ?, ?)
                            """,
                            (nm, mod, tpl, act, now_seed, now_seed),
                        )
                        existing.add(nm.lower())
        except Exception:
            pass


@contextmanager
def get_conn():
    db_path = get_active_db_path()
    db_path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(db_path), check_same_thread=False)
    conn.row_factory = sqlite3.Row
    try:
        yield conn
        conn.commit()
    finally:
        conn.close()


def add_dicom_log(
    event_type: str,
    status: str,
    message: str,
    remote_ae: str = "",
    remote_ip: str = "",
) -> None:
    with get_conn() as conn:
        conn.execute(
            """
            INSERT INTO dicom_logs (timestamp, event_type, remote_ae, remote_ip, status, message)
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            (_utc_now(), event_type, remote_ae, remote_ip, status, message),
        )


def list_dicom_logs(limit: int = 100) -> list[dict[str, Any]]:
    with get_conn() as conn:
        rows = conn.execute(
            "SELECT * FROM dicom_logs ORDER BY id DESC LIMIT ?", (limit,)
        ).fetchall()
        return [dict(r) for r in rows]


def upsert_study(data: dict[str, Any]) -> None:
    now = _utc_now()
    with get_conn() as conn:
        conn.execute(
            """
            INSERT INTO studies (
                study_instance_uid, patient_name, patient_id, patient_birth_date,
                patient_sex, study_date, study_time, study_description,
                referring_physician, performing_physician, institution_name,
                accession_number, modality, calling_ae_title, source_ip,
                clinical_notes, created_at, updated_at
            ) VALUES (
                :study_instance_uid, :patient_name, :patient_id, :patient_birth_date,
                :patient_sex, :study_date, :study_time, :study_description,
                :referring_physician, :performing_physician, :institution_name,
                :accession_number, :modality, :calling_ae_title, :source_ip,
                :clinical_notes, :created_at, :updated_at
            )
            ON CONFLICT(study_instance_uid) DO UPDATE SET
                patient_name = COALESCE(NULLIF(excluded.patient_name, ''), studies.patient_name),
                patient_id = COALESCE(NULLIF(excluded.patient_id, ''), studies.patient_id),
                study_description = COALESCE(NULLIF(excluded.study_description, ''), studies.study_description),
                modality = COALESCE(NULLIF(excluded.modality, ''), studies.modality),
                calling_ae_title = COALESCE(NULLIF(excluded.calling_ae_title, ''), studies.calling_ae_title),
                source_ip = COALESCE(NULLIF(excluded.source_ip, ''), studies.source_ip),
                updated_at = excluded.updated_at
            """,
            {
                "study_instance_uid": data["study_instance_uid"],
                "patient_name": data.get("patient_name", ""),
                "patient_id": data.get("patient_id", ""),
                "patient_birth_date": data.get("patient_birth_date", ""),
                "patient_sex": data.get("patient_sex", ""),
                "study_date": data.get("study_date", ""),
                "study_time": data.get("study_time", ""),
                "study_description": data.get("study_description", ""),
                "referring_physician": data.get("referring_physician", ""),
                "performing_physician": data.get("performing_physician", ""),
                "institution_name": data.get("institution_name", ""),
                "accession_number": data.get("accession_number", ""),
                "modality": data.get("modality", "US"),
                "calling_ae_title": data.get("calling_ae_title", ""),
                "source_ip": data.get("source_ip", ""),
                "clinical_notes": data.get("clinical_notes", ""),
                "created_at": now,
                "updated_at": now,
            },
        )


def upsert_series(data: dict[str, Any]) -> None:
    now = _utc_now()
    with get_conn() as conn:
        conn.execute(
            """
            INSERT INTO series (
                series_instance_uid, study_instance_uid, series_number,
                series_description, modality, created_at
            ) VALUES (
                :series_instance_uid, :study_instance_uid, :series_number,
                :series_description, :modality, :created_at
            )
            ON CONFLICT(series_instance_uid) DO NOTHING
            """,
            {
                "series_instance_uid": data["series_instance_uid"],
                "study_instance_uid": data["study_instance_uid"],
                "series_number": str(data.get("series_number", "")),
                "series_description": data.get("series_description", ""),
                "modality": data.get("modality", "US"),
                "created_at": now,
            },
        )


def upsert_instance(data: dict[str, Any]) -> None:
    now = _utc_now()
    with get_conn() as conn:
        conn.execute(
            """
            INSERT INTO instances (
                sop_instance_uid, series_instance_uid, study_instance_uid,
                sop_class_uid, instance_number, file_path, rows, columns,
                number_of_frames, pixel_spacing_x, pixel_spacing_y,
                photometric_interpretation, window_center, window_width,
                annotations_json, adjustments_json, is_modified, created_at, updated_at
            ) VALUES (
                :sop_instance_uid, :series_instance_uid, :study_instance_uid,
                :sop_class_uid, :instance_number, :file_path, :rows, :columns,
                :number_of_frames, :pixel_spacing_x, :pixel_spacing_y,
                :photometric_interpretation, :window_center, :window_width,
                '[]', '{}', 0, :created_at, :updated_at
            )
            ON CONFLICT(sop_instance_uid) DO UPDATE SET
                file_path = excluded.file_path,
                rows = excluded.rows,
                columns = excluded.columns,
                number_of_frames = excluded.number_of_frames,
                pixel_spacing_x = excluded.pixel_spacing_x,
                pixel_spacing_y = excluded.pixel_spacing_y,
                updated_at = excluded.updated_at
            """,
            {
                "sop_instance_uid": data["sop_instance_uid"],
                "series_instance_uid": data["series_instance_uid"],
                "study_instance_uid": data["study_instance_uid"],
                "sop_class_uid": data.get("sop_class_uid", ""),
                "instance_number": int(data.get("instance_number") or 1),
                "file_path": data["file_path"],
                "rows": int(data.get("rows") or 0),
                "columns": int(data.get("columns") or 0),
                "number_of_frames": int(data.get("number_of_frames") or 1),
                "pixel_spacing_x": float(data.get("pixel_spacing_x") or 0.0),
                "pixel_spacing_y": float(data.get("pixel_spacing_y") or 0.0),
                "photometric_interpretation": data.get("photometric_interpretation", ""),
                "window_center": float(data.get("window_center") or 128.0),
                "window_width": float(data.get("window_width") or 256.0),
                "created_at": now,
                "updated_at": now,
            },
        )


def list_studies(search: str = "") -> list[dict[str, Any]]:
    return list_studies_filtered(search=search, page=1, page_size=5000)["studies"]


def list_studies_filtered(
    search: str = "",
    patient_id: str = "",
    patient_name: str = "",
    hospital: str = "",
    study_date: str = "",
    description: str = "",
    page: int = 1,
    page_size: int = 100,
) -> dict[str, Any]:
    where_clauses: list[str] = []
    params: list[Any] = []

    if search.strip():
        like = f"%{search.strip()}%"
        where_clauses.append(
            "(s.patient_name LIKE ? OR s.patient_id LIKE ? OR s.study_description LIKE ? "
            "OR s.institution_name LIKE ? OR s.calling_ae_title LIKE ? OR s.accession_number LIKE ?)"
        )
        params.extend([like, like, like, like, like, like])
    if patient_id.strip():
        where_clauses.append("s.patient_id LIKE ?")
        params.append(f"%{patient_id.strip()}%")
    if patient_name.strip():
        where_clauses.append("s.patient_name LIKE ?")
        params.append(f"%{patient_name.strip()}%")
    if hospital.strip():
        where_clauses.append("(s.institution_name LIKE ? OR s.calling_ae_title LIKE ?)")
        params.extend([f"%{hospital.strip()}%", f"%{hospital.strip()}%"])
    if study_date.strip():
        d_clean = study_date.strip().replace("-", "")
        where_clauses.append("(s.study_date LIKE ? OR s.study_date LIKE ?)")
        params.extend([f"%{study_date.strip()}%", f"%{d_clean}%"])
    if description.strip():
        where_clauses.append("s.study_description LIKE ?")
        params.append(f"%{description.strip()}%")

    where_sql = (" WHERE " + " AND ".join(where_clauses)) if where_clauses else ""

    page = max(1, int(page))
    page_size = max(1, min(int(page_size), 5000))
    offset = (page - 1) * page_size

    with get_conn() as conn:
        total = conn.execute(
            f"SELECT COUNT(*) AS cnt FROM studies s{where_sql}",
            tuple(params),
        ).fetchone()["cnt"]

        query = f"""
            SELECT s.*,
                   COUNT(i.sop_instance_uid) AS image_count,
                   SUM(CASE WHEN i.number_of_frames > 1 THEN 1 ELSE 0 END) AS cine_count
            FROM studies s
            LEFT JOIN instances i ON s.study_instance_uid = i.study_instance_uid
            {where_sql}
            GROUP BY s.study_instance_uid
            ORDER BY s.study_date DESC, s.updated_at DESC
            LIMIT ? OFFSET ?
        """
        rows = conn.execute(query, tuple(params) + (page_size, offset)).fetchall()
        return {
            "studies": [dict(r) for r in rows],
            "total": int(total),
            "page": page,
            "page_size": page_size,
        }


def get_study_detail(study_uid: str) -> dict[str, Any] | None:
    with get_conn() as conn:
        study = conn.execute(
            "SELECT * FROM studies WHERE study_instance_uid = ?", (study_uid,)
        ).fetchone()
        if not study:
            return None
        series_rows = conn.execute(
            "SELECT * FROM series WHERE study_instance_uid = ? ORDER BY series_number",
            (study_uid,),
        ).fetchall()
        instance_rows = conn.execute(
            "SELECT * FROM instances WHERE study_instance_uid = ? ORDER BY instance_number, created_at",
            (study_uid,),
        ).fetchall()
        result = dict(study)
        result["series"] = [dict(r) for r in series_rows]
        instances = []
        for r in instance_rows:
            d = dict(r)
            d["annotations"] = json.loads(d.pop("annotations_json", "[]") or "[]")
            d["adjustments"] = json.loads(d.pop("adjustments_json", "{}") or "{}")
            instances.append(d)
        result["instances"] = instances
        return result


def update_study_metadata(study_uid: str, fields: dict[str, Any]) -> bool:
    allowed = {
        "patient_name",
        "patient_id",
        "patient_birth_date",
        "patient_sex",
        "study_date",
        "study_description",
        "referring_physician",
        "performing_physician",
        "institution_name",
        "accession_number",
        "clinical_notes",
    }
    updates = {k: v for k, v in fields.items() if k in allowed and v is not None}
    if not updates:
        return False
    updates["updated_at"] = _utc_now()
    set_clause = ", ".join(f"{k} = :{k}" for k in updates)
    updates["study_instance_uid"] = study_uid
    with get_conn() as conn:
        cur = conn.execute(
            f"UPDATE studies SET {set_clause} WHERE study_instance_uid = :study_instance_uid",
            updates,
        )
        return cur


# --- Database Backup, Non-Overlapping Import & Switching ---

def backup_active_database_bytes() -> tuple[str, bytes]:
    import tempfile

    src_path = get_active_db_path()
    with tempfile.NamedTemporaryFile(suffix=".db", delete=False) as tf:
        tmp_path = Path(tf.name)
    try:
        src_conn = sqlite3.connect(str(src_path))
        dst_conn = sqlite3.connect(str(tmp_path))
        with dst_conn:
            src_conn.backup(dst_conn)
        dst_conn.close()
        src_conn.close()
        data = tmp_path.read_bytes()
    finally:
        if tmp_path.exists():
            tmp_path.unlink(missing_ok=True)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")
    return f"{src_path.stem}_backup_{stamp}.db", data


def list_available_databases() -> list[dict[str, Any]]:
    active = get_active_db_path().resolve()
    candidates: list[Path] = []
    if DB_FILE_PATH.exists():
        candidates.append(DB_FILE_PATH.resolve())
    DATABASES_DIR.mkdir(parents=True, exist_ok=True)
    for p in sorted(DATABASES_DIR.glob("*.db")):
        rp = p.resolve()
        if rp not in candidates:
            candidates.append(rp)

    out: list[dict[str, Any]] = []
    for p in candidates:
        st = p.stat()
        out.append(
            {
                "id": p.name if p.parent == DATABASES_DIR else "__default__",
                "name": p.name,
                "size_kb": round(st.st_size / 1024.0, 1),
                "modified_at": datetime.fromtimestamp(st.st_mtime, timezone.utc).isoformat(timespec="seconds"),
                "is_active": p == active,
            }
        )
    return out


def import_database_bytes(filename: str, raw_bytes: bytes) -> dict[str, Any]:
    import io
    import zipfile
    from app.config import STORAGE_PATH

    db_bytes = raw_bytes
    extracted_dicoms = 0
    path_remap: dict[str, str] = {}

    if filename.lower().endswith(".zip") or zipfile.is_zipfile(io.BytesIO(raw_bytes)):
        with zipfile.ZipFile(io.BytesIO(raw_bytes)) as zf:
            db_member = next((n for n in zf.namelist() if n.lower().endswith(".db")), None)
            if not db_member:
                raise ValueError("ZIP archive does not contain a .db database file.")
            db_bytes = zf.read(db_member)
            STORAGE_PATH.mkdir(parents=True, exist_ok=True)
            for name in zf.namelist():
                if name == db_member or name.endswith("/") or not name.lower().startswith("dicom/"):
                    continue
                rel = Path(name).relative_to("dicom")
                dest_dcm = (STORAGE_PATH / rel).resolve()
                if STORAGE_PATH.resolve() not in dest_dcm.parents and dest_dcm != STORAGE_PATH.resolve():
                    continue
                dest_dcm.parent.mkdir(parents=True, exist_ok=True)
                if not dest_dcm.exists():
                    dest_dcm.write_bytes(zf.read(name))
                path_remap[rel.as_posix()] = str(dest_dcm)
                extracted_dicoms += 1

    if not db_bytes.startswith(b"SQLite format 3\x00"):
        raise ValueError("Invalid SQLite database file (.db or full backup .zip required).")

    DATABASES_DIR.mkdir(parents=True, exist_ok=True)
    stem = "".join(ch if ch.isalnum() or ch in ("-", "_") else "_" for ch in Path(filename).stem).strip("_") or "imported_db"
    dest = (DATABASES_DIR / f"{stem}.db").resolve()
    # Never overlap/overwrite existing database files
    counter = 1
    while dest.exists() or dest == DB_FILE_PATH.resolve() or dest == get_active_db_path().resolve():
        dest = (DATABASES_DIR / f"{stem}_{counter}.db").resolve()
        counter += 1

    dest.write_bytes(db_bytes)
    try:
        c = sqlite3.connect(str(dest))
        c.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()
        if path_remap:
            rows = c.execute("SELECT sop_instance_uid, file_path FROM instances").fetchall()
            for sop_uid, old_fp in rows:
                norm = str(old_fp or "").replace("\\", "/")
                for rel_key, new_fp in path_remap.items():
                    if norm.endswith(rel_key):
                        c.execute("UPDATE instances SET file_path = ? WHERE sop_instance_uid = ?", (new_fp, sop_uid))
                        break
            c.commit()
        c.close()
    except Exception as exc:
        dest.unlink(missing_ok=True)
        raise ValueError(f"Corrupted SQLite database: {exc}")

    return {
        "id": dest.name,
        "name": dest.name,
        "size_kb": round(len(db_bytes) / 1024.0, 1),
        "images_restored": extracted_dicoms,
    }


def backup_full_package_bytes(db_id: str | None = None) -> tuple[str, bytes]:
    import io
    import zipfile
    from app.config import STORAGE_PATH

    if db_id:
        db_name, db_bytes = backup_database_by_id_bytes(db_id)
    else:
        db_name, db_bytes = backup_active_database_bytes()

    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("database.db", db_bytes)
        if STORAGE_PATH.exists():
            for p in STORAGE_PATH.rglob("*"):
                if p.is_file():
                    rel = p.relative_to(STORAGE_PATH).as_posix()
                    zf.write(p, arcname=f"dicom/{rel}")

    zip_name = f"{Path(db_name).stem}_FULL_WITH_IMAGES.zip"
    return zip_name, buf.getvalue()


def switch_database(db_id: str) -> Path:
    if db_id == "__default__":
        target = DB_FILE_PATH.resolve()
    else:
        safe_name = Path(db_id).name
        target = (DATABASES_DIR / safe_name).resolve()
    if not target.exists() or not target.is_file():
        raise FileNotFoundError("Selected database not found.")
    set_active_db_path(target)
    init_db()
    return target


def list_auth_logs_paginated(page: int = 1, page_size: int = 20) -> dict[str, Any]:
    safe_page = max(1, int(page))
    safe_size = max(1, min(200, int(page_size)))
    offset = (safe_page - 1) * safe_size
    with get_conn() as conn:
        total_row = conn.execute("SELECT COUNT(*) AS cnt FROM auth_logs").fetchone()
        total = int(total_row["cnt"]) if total_row else 0
        rows = conn.execute(
            "SELECT * FROM auth_logs ORDER BY id DESC LIMIT ? OFFSET ?",
            (safe_size, offset),
        ).fetchall()
    total_pages = max(1, (total + safe_size - 1) // safe_size)
    return {
        "items": [dict(r) for r in rows],
        "total": total,
        "page": safe_page,
        "page_size": safe_size,
        "total_pages": total_pages,
    }


def backup_database_by_id_bytes(db_id: str) -> tuple[str, bytes]:
    import tempfile

    if db_id == "__default__" or not db_id:
        src_path = DB_FILE_PATH.resolve()
    else:
        safe_name = Path(db_id).name
        src_path = (DATABASES_DIR / safe_name).resolve()
    if not src_path.exists() or not src_path.is_file():
        raise FileNotFoundError("Selected database not found.")

    with tempfile.NamedTemporaryFile(suffix=".db", delete=False) as tf:
        tmp_path = Path(tf.name)
    try:
        src_conn = sqlite3.connect(str(src_path))
        dst_conn = sqlite3.connect(str(tmp_path))
        with dst_conn:
            src_conn.backup(dst_conn)
        dst_conn.close()
        src_conn.close()
        data = tmp_path.read_bytes()
    finally:
        if tmp_path.exists():
            tmp_path.unlink(missing_ok=True)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")
    return f"{src_path.stem}_backup_{stamp}.db", data


def _hash_master_secret(secret: str, salt_hex: str | None = None) -> str:
    import hashlib
    import secrets as _secrets

    salt = bytes.fromhex(salt_hex) if salt_hex else _secrets.token_bytes(16)
    digest = hashlib.pbkdf2_hmac("sha256", secret.encode("utf-8"), salt, 120_000)
    return f"{salt.hex()}:{digest.hex()}"


def _verify_master_secret(secret: str, stored: str) -> bool:
    import hashlib
    import hmac

    if ":" not in stored:
        return False
    salt_hex, digest_hex = stored.split(":", 1)
    try:
        salt = bytes.fromhex(salt_hex)
    except ValueError:
        return False
    expected = hashlib.pbkdf2_hmac("sha256", secret.encode("utf-8"), salt, 120_000).hex()
    return hmac.compare_digest(expected, digest_hex)


def get_app_setting(key: str, default: str = "") -> str:
    with get_conn() as conn:
        row = conn.execute("SELECT value FROM app_settings WHERE key = ?", (key,)).fetchone()
        return str(row["value"]) if row and row["value"] is not None else default


def set_app_setting(key: str, value: str) -> None:
    with get_conn() as conn:
        conn.execute(
            """
            INSERT INTO app_settings (key, value) VALUES (?, ?)
            ON CONFLICT(key) DO UPDATE SET value = excluded.value
            """,
            (key, value),
        )


def verify_db_manager_master_password(password: str) -> bool:
    stored = get_app_setting("db_manager_master_hash", "").strip()
    if not stored:
        stored = _hash_master_secret("CliniView@786")
        set_app_setting("db_manager_master_hash", stored)
    return _verify_master_secret(password, stored)


def set_db_manager_master_password(new_password: str) -> None:
    if len(new_password) < 6:
        raise ValueError("Master password must be at least 6 characters.")
    set_app_setting("db_manager_master_hash", _hash_master_secret(new_password))


def delete_database_by_id(db_id: str) -> str:
    if not db_id or db_id == "__default__":
        raise ValueError("The default primary database cannot be deleted.")
    safe_name = Path(db_id).name
    target = (DATABASES_DIR / safe_name).resolve()
    if DATABASES_DIR.resolve() not in target.parents:
        raise ValueError("Invalid database path.")
    if not target.exists() or not target.is_file():
        raise FileNotFoundError("Selected database not found.")
    if target == get_active_db_path().resolve():
        raise ValueError("Cannot delete the currently active database. Switch to another database first.")
    target.unlink()
    return safe_name


def add_dbm_security_log(event: str, ip_address: str = "", details: str = "") -> None:
    with get_conn() as conn:
        conn.execute(
            """
            INSERT INTO db_manager_security_logs (timestamp, event, ip_address, details)
            VALUES (?, ?, ?, ?)
            """,
            (_utc_now(), event, ip_address, details),
        )


def list_dbm_security_logs(limit: int = 100) -> list[dict[str, Any]]:
    with get_conn() as conn:
        rows = conn.execute(
            "SELECT * FROM db_manager_security_logs ORDER BY id DESC LIMIT ?",
            (max(1, min(500, int(limit))),),
        ).fetchall()
        return [dict(r) for r in rows]


DEFAULT_REPORT_LAYOUT: dict[str, Any] = {
    "header_mode": "both",          # both | name_only | logo_only | none
    "header_align": "left",         # left | center | right
    "show_header_line": True,
    "show_barcode": True,
    "patient_layout": "classic_split",  # classic_split | boxed_grid | compact_banner | stacked_cards | minimal_clean | barcode_right
    "consultant_position": "both",  # top | bottom | both
    "consultant_align": "right",    # left | center | right
}


def get_report_layout_config() -> dict[str, Any]:
    raw = get_app_setting("report_layout_config", "").strip()
    if not raw:
        return dict(DEFAULT_REPORT_LAYOUT)
    try:
        parsed = json.loads(raw)
        if isinstance(parsed, dict):
            return {**DEFAULT_REPORT_LAYOUT, **parsed}
    except Exception:
        pass
    return dict(DEFAULT_REPORT_LAYOUT)


def save_report_layout_config(cfg: dict[str, Any]) -> dict[str, Any]:
    merged = {**DEFAULT_REPORT_LAYOUT, **{k: v for k, v in cfg.items() if k in DEFAULT_REPORT_LAYOUT}}
    set_app_setting("report_layout_config", json.dumps(merged))
    return merged


def get_user_sync_state(username: str) -> dict[str, Any]:
    raw = get_app_setting(f"user_sync_{username.strip().lower()}", "").strip()
    if not raw:
        return {}
    try:
        return json.loads(raw)
    except Exception:
        return {}


def save_user_sync_state(username: str, state_data: dict[str, Any]) -> dict[str, Any]:
    payload = {
        "study_uid": str(state_data.get("study_uid") or ""),
        "sop_uid": str(state_data.get("sop_uid") or ""),
        "frame_index": int(state_data.get("frame_index") or 0),
        "updated_at": _utc_now(),
    }
    set_app_setting(f"user_sync_{username.strip().lower()}", json.dumps(payload))
    return payload.rowcount > 0


def get_instance(sop_uid: str) -> dict[str, Any] | None:
    with get_conn() as conn:
        row = conn.execute(
            "SELECT * FROM instances WHERE sop_instance_uid = ?", (sop_uid,)
        ).fetchone()
        if not row:
            return None
        d = dict(row)
        d["annotations"] = json.loads(d.pop("annotations_json", "[]") or "[]")
        d["adjustments"] = json.loads(d.pop("adjustments_json", "{}") or "{}")
        return d


def save_instance_edits(
    sop_uid: str,
    annotations: list[Any] | None = None,
    adjustments: dict[str, Any] | None = None,
) -> bool:
    now = _utc_now()
    with get_conn() as conn:
        row = conn.execute(
            "SELECT annotations_json, adjustments_json FROM instances WHERE sop_instance_uid = ?",
            (sop_uid,),
        ).fetchone()
        if not row:
            return False
        ann_json = (
            json.dumps(annotations) if annotations is not None else row["annotations_json"]
        )
        adj_json = (
            json.dumps(adjustments) if adjustments is not None else row["adjustments_json"]
        )
        conn.execute(
            """
            UPDATE instances
            SET annotations_json = ?, adjustments_json = ?, is_modified = 1, updated_at = ?
            WHERE sop_instance_uid = ?
            """,
            (ann_json, adj_json, now, sop_uid),
        )
        return True


def delete_study(study_uid: str) -> list[str]:
    with get_conn() as conn:
        rows = conn.execute(
            "SELECT file_path FROM instances WHERE study_instance_uid = ?",
            (study_uid,),
        ).fetchall()
        paths = [r["file_path"] for r in rows]
        conn.execute("DELETE FROM studies WHERE study_instance_uid = ?", (study_uid,))
        return paths


# --- User, Session & Auth Audit Log Operations ---

def _deserialize_user(row: sqlite3.Row | None) -> dict[str, Any] | None:
    if not row:
        return None
    d = dict(row)
    d["screens"] = json.loads(d.pop("screens_json", "[]") or "[]")
    d["rights"] = json.loads(d.pop("rights_json", "[]") or "[]")
    d["is_admin"] = bool(d.get("is_admin"))
    d["is_active"] = bool(d.get("is_active"))
    d["tutorial_skipped"] = bool(d.get("tutorial_skipped"))
    return d


def get_user_by_username(username: str) -> dict[str, Any] | None:
    with get_conn() as conn:
        row = conn.execute("SELECT * FROM users WHERE username = ?", (username,)).fetchone()
        return _deserialize_user(row)


def get_user_by_id(user_id: int) -> dict[str, Any] | None:
    with get_conn() as conn:
        row = conn.execute("SELECT * FROM users WHERE id = ?", (user_id,)).fetchone()
        return _deserialize_user(row)


def list_users() -> list[dict[str, Any]]:
    with get_conn() as conn:
        rows = conn.execute("SELECT * FROM users ORDER BY is_admin DESC, id ASC").fetchall()
        users = []
        for r in rows:
            u = _deserialize_user(r)
            if u:
                u.pop("password_hash", None)
                users.append(u)
        return users


def create_user(
    username: str,
    full_name: str,
    password_hash: str,
    screens: list[str],
    rights: list[str],
    is_admin: bool = False,
    is_active: bool = True,
) -> dict[str, Any]:
    now = _utc_now()
    with get_conn() as conn:
        cur = conn.execute(
            """
            INSERT INTO users (
                username, full_name, password_hash, screens_json, rights_json,
                is_admin, is_active, created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                username.strip(),
                full_name.strip(),
                password_hash,
                json.dumps(screens),
                json.dumps(rights),
                1 if is_admin else 0,
                1 if is_active else 0,
                now,
                now,
            ),
        )
        user_id = cur.lastrowid
    u = get_user_by_id(int(user_id))
    assert u is not None
    u.pop("password_hash", None)
    return u


def update_user(
    user_id: int,
    full_name: str | None = None,
    password_hash: str | None = None,
    screens: list[str] | None = None,
    rights: list[str] | None = None,
    is_active: bool | None = None,
) -> dict[str, Any] | None:
    user = get_user_by_id(user_id)
    if not user:
        return None
    updates: dict[str, Any] = {"updated_at": _utc_now(), "id": user_id}
    if full_name is not None:
        updates["full_name"] = full_name.strip()
    if password_hash is not None:
        updates["password_hash"] = password_hash
    # Protected default admin always keeps full screens, full rights, and active status
    if not user["is_admin"]:
        if screens is not None:
            updates["screens_json"] = json.dumps(screens)
        if rights is not None:
            updates["rights_json"] = json.dumps(rights)
        if is_active is not None:
            updates["is_active"] = 1 if is_active else 0

    cols = [k for k in updates if k != "id"]
    set_clause = ", ".join(f"{k} = :{k}" for k in cols)
    with get_conn() as conn:
        conn.execute(f"UPDATE users SET {set_clause} WHERE id = :id", updates)
    updated = get_user_by_id(user_id)
    if updated:
        updated.pop("password_hash", None)
    return updated


def delete_user(user_id: int) -> tuple[bool, str]:
    user = get_user_by_id(user_id)
    if not user:
        return False, "User not found"
    if user["is_admin"] or user["username"].lower() in ("admin", "superadmin"):
        return False, "Default admin / superadmin user cannot be deleted"
    with get_conn() as conn:
        conn.execute("DELETE FROM users WHERE id = ?", (user_id,))
    return True, "User deleted"


def create_session(token: str, user_id: int, ip_address: str, expires_at: str) -> None:
    with get_conn() as conn:
        conn.execute(
            """
            INSERT INTO sessions (token, user_id, ip_address, created_at, expires_at)
            VALUES (?, ?, ?, ?, ?)
            """,
            (token, user_id, ip_address, _utc_now(), expires_at),
        )


def get_session_user(token: str) -> dict[str, Any] | None:
    with get_conn() as conn:
        row = conn.execute(
            """
            SELECT u.*, s.expires_at
            FROM sessions s
            JOIN users u ON u.id = s.user_id
            WHERE s.token = ?
            """,
            (token,),
        ).fetchone()
        if not row:
            return None
        expires_at = row["expires_at"]
        if expires_at < _utc_now():
            conn.execute("DELETE FROM sessions WHERE token = ?", (token,))
            return None
        u = _deserialize_user(row)
        if u and u["is_active"]:
            u.pop("password_hash", None)
            u.pop("expires_at", None)
            return u
        return None


def delete_session(token: str) -> None:
    with get_conn() as conn:
        conn.execute("DELETE FROM sessions WHERE token = ?", (token,))


def add_auth_log(username: str, action: str, ip_address: str = "", details: str = "") -> None:
    with get_conn() as conn:
        conn.execute(
            """
            INSERT INTO auth_logs (timestamp, username, action, ip_address, details)
            VALUES (?, ?, ?, ?, ?)
            """,
            (_utc_now(), username, action, ip_address, details),
        )


def list_auth_logs(limit: int = 200) -> list[dict[str, Any]]:
    with get_conn() as conn:
        rows = conn.execute(
            "SELECT * FROM auth_logs ORDER BY id DESC LIMIT ?", (limit,)
        ).fetchall()
        return [dict(r) for r in rows]


# --- Odoo API Connector Gateway Keys ---

def create_odoo_api_key(label: str, key_prefix: str, key_hash: str) -> dict[str, Any]:
    now = _utc_now()
    with get_conn() as conn:
        cur = conn.execute(
            """
            INSERT INTO odoo_api_keys (label, key_prefix, key_hash, is_active, created_at, last_used_at)
            VALUES (?, ?, ?, 1, ?, '')
            """,
            (label.strip(), key_prefix, key_hash, now),
        )
        row = conn.execute(
            "SELECT id, label, key_prefix, is_active, created_at, last_used_at FROM odoo_api_keys WHERE id = ?",
            (cur.lastrowid,),
        ).fetchone()
        return dict(row)


def list_odoo_api_keys() -> list[dict[str, Any]]:
    with get_conn() as conn:
        rows = conn.execute(
            "SELECT id, label, key_prefix, is_active, created_at, last_used_at FROM odoo_api_keys ORDER BY id DESC"
        ).fetchall()
        return [dict(r) for r in rows]


def verify_odoo_api_key(key_hash: str) -> dict[str, Any] | None:
    with get_conn() as conn:
        row = conn.execute(
            "SELECT id, label, key_prefix, is_active FROM odoo_api_keys WHERE key_hash = ? AND is_active = 1",
            (key_hash,),
        ).fetchone()
        if not row:
            return None
        conn.execute(
            "UPDATE odoo_api_keys SET last_used_at = ? WHERE id = ?",
            (_utc_now(), row["id"]),
        )
        return dict(row)


def delete_odoo_api_key(key_id: int) -> bool:
    with get_conn() as conn:
        cur = conn.execute("DELETE FROM odoo_api_keys WHERE id = ?", (key_id,))
        return cur


# --- Database Backup, Non-Overlapping Import & Switching ---

def backup_active_database_bytes() -> tuple[str, bytes]:
    import tempfile

    src_path = get_active_db_path()
    with tempfile.NamedTemporaryFile(suffix=".db", delete=False) as tf:
        tmp_path = Path(tf.name)
    try:
        src_conn = sqlite3.connect(str(src_path))
        dst_conn = sqlite3.connect(str(tmp_path))
        with dst_conn:
            src_conn.backup(dst_conn)
        dst_conn.close()
        src_conn.close()
        data = tmp_path.read_bytes()
    finally:
        if tmp_path.exists():
            tmp_path.unlink(missing_ok=True)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")
    return f"{src_path.stem}_backup_{stamp}.db", data


def list_available_databases() -> list[dict[str, Any]]:
    active = get_active_db_path().resolve()
    candidates: list[Path] = []
    if DB_FILE_PATH.exists():
        candidates.append(DB_FILE_PATH.resolve())
    DATABASES_DIR.mkdir(parents=True, exist_ok=True)
    for p in sorted(DATABASES_DIR.glob("*.db")):
        rp = p.resolve()
        if rp not in candidates:
            candidates.append(rp)

    out: list[dict[str, Any]] = []
    for p in candidates:
        st = p.stat()
        out.append(
            {
                "id": p.name if p.parent == DATABASES_DIR else "__default__",
                "name": p.name,
                "size_kb": round(st.st_size / 1024.0, 1),
                "modified_at": datetime.fromtimestamp(st.st_mtime, timezone.utc).isoformat(timespec="seconds"),
                "is_active": p == active,
            }
        )
    return out


def import_database_bytes(filename: str, raw_bytes: bytes) -> dict[str, Any]:
    import io
    import zipfile
    from app.config import STORAGE_PATH

    db_bytes = raw_bytes
    extracted_dicoms = 0
    path_remap: dict[str, str] = {}

    if filename.lower().endswith(".zip") or zipfile.is_zipfile(io.BytesIO(raw_bytes)):
        with zipfile.ZipFile(io.BytesIO(raw_bytes)) as zf:
            db_member = next((n for n in zf.namelist() if n.lower().endswith(".db")), None)
            if not db_member:
                raise ValueError("ZIP archive does not contain a .db database file.")
            db_bytes = zf.read(db_member)
            STORAGE_PATH.mkdir(parents=True, exist_ok=True)
            for name in zf.namelist():
                if name == db_member or name.endswith("/") or not name.lower().startswith("dicom/"):
                    continue
                rel = Path(name).relative_to("dicom")
                dest_dcm = (STORAGE_PATH / rel).resolve()
                if STORAGE_PATH.resolve() not in dest_dcm.parents and dest_dcm != STORAGE_PATH.resolve():
                    continue
                dest_dcm.parent.mkdir(parents=True, exist_ok=True)
                if not dest_dcm.exists():
                    dest_dcm.write_bytes(zf.read(name))
                path_remap[rel.as_posix()] = str(dest_dcm)
                extracted_dicoms += 1

    if not db_bytes.startswith(b"SQLite format 3\x00"):
        raise ValueError("Invalid SQLite database file (.db or full backup .zip required).")

    DATABASES_DIR.mkdir(parents=True, exist_ok=True)
    stem = "".join(ch if ch.isalnum() or ch in ("-", "_") else "_" for ch in Path(filename).stem).strip("_") or "imported_db"
    dest = (DATABASES_DIR / f"{stem}.db").resolve()
    # Never overlap/overwrite existing database files
    counter = 1
    while dest.exists() or dest == DB_FILE_PATH.resolve() or dest == get_active_db_path().resolve():
        dest = (DATABASES_DIR / f"{stem}_{counter}.db").resolve()
        counter += 1

    dest.write_bytes(db_bytes)
    try:
        c = sqlite3.connect(str(dest))
        c.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()
        if path_remap:
            rows = c.execute("SELECT sop_instance_uid, file_path FROM instances").fetchall()
            for sop_uid, old_fp in rows:
                norm = str(old_fp or "").replace("\\", "/")
                for rel_key, new_fp in path_remap.items():
                    if norm.endswith(rel_key):
                        c.execute("UPDATE instances SET file_path = ? WHERE sop_instance_uid = ?", (new_fp, sop_uid))
                        break
            c.commit()
        c.close()
    except Exception as exc:
        dest.unlink(missing_ok=True)
        raise ValueError(f"Corrupted SQLite database: {exc}")

    return {
        "id": dest.name,
        "name": dest.name,
        "size_kb": round(len(db_bytes) / 1024.0, 1),
        "images_restored": extracted_dicoms,
    }


def backup_full_package_bytes(db_id: str | None = None) -> tuple[str, bytes]:
    import io
    import zipfile
    from app.config import STORAGE_PATH

    if db_id:
        db_name, db_bytes = backup_database_by_id_bytes(db_id)
    else:
        db_name, db_bytes = backup_active_database_bytes()

    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("database.db", db_bytes)
        if STORAGE_PATH.exists():
            for p in STORAGE_PATH.rglob("*"):
                if p.is_file():
                    rel = p.relative_to(STORAGE_PATH).as_posix()
                    zf.write(p, arcname=f"dicom/{rel}")

    zip_name = f"{Path(db_name).stem}_FULL_WITH_IMAGES.zip"
    return zip_name, buf.getvalue()


def switch_database(db_id: str) -> Path:
    if db_id == "__default__":
        target = DB_FILE_PATH.resolve()
    else:
        safe_name = Path(db_id).name
        target = (DATABASES_DIR / safe_name).resolve()
    if not target.exists() or not target.is_file():
        raise FileNotFoundError("Selected database not found.")
    set_active_db_path(target)
    init_db()
    return target


def list_auth_logs_paginated(page: int = 1, page_size: int = 20) -> dict[str, Any]:
    safe_page = max(1, int(page))
    safe_size = max(1, min(200, int(page_size)))
    offset = (safe_page - 1) * safe_size
    with get_conn() as conn:
        total_row = conn.execute("SELECT COUNT(*) AS cnt FROM auth_logs").fetchone()
        total = int(total_row["cnt"]) if total_row else 0
        rows = conn.execute(
            "SELECT * FROM auth_logs ORDER BY id DESC LIMIT ? OFFSET ?",
            (safe_size, offset),
        ).fetchall()
    total_pages = max(1, (total + safe_size - 1) // safe_size)
    return {
        "items": [dict(r) for r in rows],
        "total": total,
        "page": safe_page,
        "page_size": safe_size,
        "total_pages": total_pages,
    }


def backup_database_by_id_bytes(db_id: str) -> tuple[str, bytes]:
    import tempfile

    if db_id == "__default__" or not db_id:
        src_path = DB_FILE_PATH.resolve()
    else:
        safe_name = Path(db_id).name
        src_path = (DATABASES_DIR / safe_name).resolve()
    if not src_path.exists() or not src_path.is_file():
        raise FileNotFoundError("Selected database not found.")

    with tempfile.NamedTemporaryFile(suffix=".db", delete=False) as tf:
        tmp_path = Path(tf.name)
    try:
        src_conn = sqlite3.connect(str(src_path))
        dst_conn = sqlite3.connect(str(tmp_path))
        with dst_conn:
            src_conn.backup(dst_conn)
        dst_conn.close()
        src_conn.close()
        data = tmp_path.read_bytes()
    finally:
        if tmp_path.exists():
            tmp_path.unlink(missing_ok=True)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")
    return f"{src_path.stem}_backup_{stamp}.db", data


def _hash_master_secret(secret: str, salt_hex: str | None = None) -> str:
    import hashlib
    import secrets as _secrets

    salt = bytes.fromhex(salt_hex) if salt_hex else _secrets.token_bytes(16)
    digest = hashlib.pbkdf2_hmac("sha256", secret.encode("utf-8"), salt, 120_000)
    return f"{salt.hex()}:{digest.hex()}"


def _verify_master_secret(secret: str, stored: str) -> bool:
    import hashlib
    import hmac

    if ":" not in stored:
        return False
    salt_hex, digest_hex = stored.split(":", 1)
    try:
        salt = bytes.fromhex(salt_hex)
    except ValueError:
        return False
    expected = hashlib.pbkdf2_hmac("sha256", secret.encode("utf-8"), salt, 120_000).hex()
    return hmac.compare_digest(expected, digest_hex)


def get_app_setting(key: str, default: str = "") -> str:
    with get_conn() as conn:
        row = conn.execute("SELECT value FROM app_settings WHERE key = ?", (key,)).fetchone()
        return str(row["value"]) if row and row["value"] is not None else default


def set_app_setting(key: str, value: str) -> None:
    with get_conn() as conn:
        conn.execute(
            """
            INSERT INTO app_settings (key, value) VALUES (?, ?)
            ON CONFLICT(key) DO UPDATE SET value = excluded.value
            """,
            (key, value),
        )


def verify_db_manager_master_password(password: str) -> bool:
    stored = get_app_setting("db_manager_master_hash", "").strip()
    if not stored:
        stored = _hash_master_secret("CliniView@786")
        set_app_setting("db_manager_master_hash", stored)
    return _verify_master_secret(password, stored)


def set_db_manager_master_password(new_password: str) -> None:
    if len(new_password) < 6:
        raise ValueError("Master password must be at least 6 characters.")
    set_app_setting("db_manager_master_hash", _hash_master_secret(new_password))


def delete_database_by_id(db_id: str) -> str:
    if not db_id or db_id == "__default__":
        raise ValueError("The default primary database cannot be deleted.")
    safe_name = Path(db_id).name
    target = (DATABASES_DIR / safe_name).resolve()
    if DATABASES_DIR.resolve() not in target.parents:
        raise ValueError("Invalid database path.")
    if not target.exists() or not target.is_file():
        raise FileNotFoundError("Selected database not found.")
    if target == get_active_db_path().resolve():
        raise ValueError("Cannot delete the currently active database. Switch to another database first.")
    target.unlink()
    return safe_name


def add_dbm_security_log(event: str, ip_address: str = "", details: str = "") -> None:
    with get_conn() as conn:
        conn.execute(
            """
            INSERT INTO db_manager_security_logs (timestamp, event, ip_address, details)
            VALUES (?, ?, ?, ?)
            """,
            (_utc_now(), event, ip_address, details),
        )


def list_dbm_security_logs(limit: int = 100) -> list[dict[str, Any]]:
    with get_conn() as conn:
        rows = conn.execute(
            "SELECT * FROM db_manager_security_logs ORDER BY id DESC LIMIT ?",
            (max(1, min(500, int(limit))),),
        ).fetchall()
        return [dict(r) for r in rows]


DEFAULT_REPORT_LAYOUT: dict[str, Any] = {
    "header_mode": "both",          # both | name_only | logo_only | none
    "header_align": "left",         # left | center | right
    "show_header_line": True,
    "show_barcode": True,
    "patient_layout": "classic_split",  # classic_split | boxed_grid | compact_banner | stacked_cards | minimal_clean | barcode_right
    "consultant_position": "both",  # top | bottom | both
    "consultant_align": "right",    # left | center | right
}


def get_report_layout_config() -> dict[str, Any]:
    raw = get_app_setting("report_layout_config", "").strip()
    if not raw:
        return dict(DEFAULT_REPORT_LAYOUT)
    try:
        parsed = json.loads(raw)
        if isinstance(parsed, dict):
            return {**DEFAULT_REPORT_LAYOUT, **parsed}
    except Exception:
        pass
    return dict(DEFAULT_REPORT_LAYOUT)


def save_report_layout_config(cfg: dict[str, Any]) -> dict[str, Any]:
    merged = {**DEFAULT_REPORT_LAYOUT, **{k: v for k, v in cfg.items() if k in DEFAULT_REPORT_LAYOUT}}
    set_app_setting("report_layout_config", json.dumps(merged))
    return merged


def get_user_sync_state(username: str) -> dict[str, Any]:
    raw = get_app_setting(f"user_sync_{username.strip().lower()}", "").strip()
    if not raw:
        return {}
    try:
        return json.loads(raw)
    except Exception:
        return {}


def save_user_sync_state(username: str, state_data: dict[str, Any]) -> dict[str, Any]:
    payload = {
        "study_uid": str(state_data.get("study_uid") or ""),
        "sop_uid": str(state_data.get("sop_uid") or ""),
        "frame_index": int(state_data.get("frame_index") or 0),
        "updated_at": _utc_now(),
    }
    set_app_setting(f"user_sync_{username.strip().lower()}", json.dumps(payload))
    return payload.rowcount > 0


def set_user_tutorial_skipped(user_id: int, skipped: bool) -> None:
    with get_conn() as conn:
        conn.execute(
            "UPDATE users SET tutorial_skipped = ?, updated_at = ? WHERE id = ?",
            (1 if skipped else 0, _utc_now(), user_id),
        )


def get_branding() -> dict[str, str]:
    with get_conn() as conn:
        rows = conn.execute(
            "SELECT key, value FROM app_settings WHERE key IN ('company_name', 'company_logo')"
        ).fetchall()
        data = {r["key"]: r["value"] for r in rows}
    return {
        "company_name": data.get("company_name") or "Medical Imaging Center",
        "company_logo": data.get("company_logo") or "",
    }


def save_branding(company_name: str, company_logo: str | None = None) -> dict[str, str]:
    with get_conn() as conn:
        conn.execute(
            """
            INSERT INTO app_settings (key, value) VALUES ('company_name', ?)
            ON CONFLICT(key) DO UPDATE SET value = excluded.value
            """,
            (company_name.strip() or "Medical Imaging Center",),
        )
        if company_logo is not None:
            conn.execute(
                """
                INSERT INTO app_settings (key, value) VALUES ('company_logo', ?)
                ON CONFLICT(key) DO UPDATE SET value = excluded.value
                """,
                (company_logo,),
            )
    return get_branding()


# --- Diagnosis Master Templates ---

def list_diagnosis_masters(modality_type: str = "", active_only: bool = False) -> list[dict[str, Any]]:
    with get_conn() as conn:
        query = "SELECT * FROM diagnosis_masters WHERE 1=1"
        params: list[Any] = []
        if active_only:
            query += " AND is_active = 1"
        if modality_type.strip():
            mt = modality_type.strip().upper()
            query += " AND (UPPER(modality_type) = ? OR UPPER(modality_type) = 'ALL')"
            params.append(mt)
        query += " ORDER BY name ASC, id ASC"
        rows = conn.execute(query, tuple(params)).fetchall()
        out = []
        for r in rows:
            d = dict(r)
            d["is_active"] = bool(d.get("is_active"))
            out.append(d)
        return out


def get_diagnosis_master(master_id: int) -> dict[str, Any] | None:
    with get_conn() as conn:
        row = conn.execute("SELECT * FROM diagnosis_masters WHERE id = ?", (master_id,)).fetchone()
        if not row:
            return None
        d = dict(row)
        d["is_active"] = bool(d.get("is_active"))
        return d


def create_diagnosis_master(
    name: str,
    modality_type: str,
    template_text: str,
    is_active: bool = True,
) -> dict[str, Any]:
    now = _utc_now()
    with get_conn() as conn:
        cur = conn.execute(
            """
            INSERT INTO diagnosis_masters (name, modality_type, template_text, is_active, created_at, updated_at)
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            (name.strip(), modality_type.strip().upper() or "CR", template_text, 1 if is_active else 0, now, now),
        )
        mid = int(cur.lastrowid)
    return get_diagnosis_master(mid)  # type: ignore[return-value]


def update_diagnosis_master(
    master_id: int,
    name: str | None = None,
    modality_type: str | None = None,
    template_text: str | None = None,
    is_active: bool | None = None,
) -> dict[str, Any] | None:
    if not get_diagnosis_master(master_id):
        return None
    updates: dict[str, Any] = {"updated_at": _utc_now(), "id": master_id}
    if name is not None:
        updates["name"] = name.strip()
    if modality_type is not None:
        updates["modality_type"] = modality_type.strip().upper() or "CR"
    if template_text is not None:
        updates["template_text"] = template_text
    if is_active is not None:
        updates["is_active"] = 1 if is_active else 0
    cols = [k for k in updates if k != "id"]
    set_clause = ", ".join(f"{k} = :{k}" for k in cols)
    with get_conn() as conn:
        conn.execute(f"UPDATE diagnosis_masters SET {set_clause} WHERE id = :id", updates)
    return get_diagnosis_master(master_id)


def delete_diagnosis_master(master_id: int) -> bool:
    with get_conn() as conn:
        cur = conn.execute("DELETE FROM diagnosis_masters WHERE id = ?", (master_id,))
        return cur


# --- Database Backup, Non-Overlapping Import & Switching ---

def backup_active_database_bytes() -> tuple[str, bytes]:
    import tempfile

    src_path = get_active_db_path()
    with tempfile.NamedTemporaryFile(suffix=".db", delete=False) as tf:
        tmp_path = Path(tf.name)
    try:
        src_conn = sqlite3.connect(str(src_path))
        dst_conn = sqlite3.connect(str(tmp_path))
        with dst_conn:
            src_conn.backup(dst_conn)
        dst_conn.close()
        src_conn.close()
        data = tmp_path.read_bytes()
    finally:
        if tmp_path.exists():
            tmp_path.unlink(missing_ok=True)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")
    return f"{src_path.stem}_backup_{stamp}.db", data


def list_available_databases() -> list[dict[str, Any]]:
    active = get_active_db_path().resolve()
    candidates: list[Path] = []
    if DB_FILE_PATH.exists():
        candidates.append(DB_FILE_PATH.resolve())
    DATABASES_DIR.mkdir(parents=True, exist_ok=True)
    for p in sorted(DATABASES_DIR.glob("*.db")):
        rp = p.resolve()
        if rp not in candidates:
            candidates.append(rp)

    out: list[dict[str, Any]] = []
    for p in candidates:
        st = p.stat()
        out.append(
            {
                "id": p.name if p.parent == DATABASES_DIR else "__default__",
                "name": p.name,
                "size_kb": round(st.st_size / 1024.0, 1),
                "modified_at": datetime.fromtimestamp(st.st_mtime, timezone.utc).isoformat(timespec="seconds"),
                "is_active": p == active,
            }
        )
    return out


def import_database_bytes(filename: str, raw_bytes: bytes) -> dict[str, Any]:
    import io
    import zipfile
    from app.config import STORAGE_PATH

    db_bytes = raw_bytes
    extracted_dicoms = 0
    path_remap: dict[str, str] = {}

    if filename.lower().endswith(".zip") or zipfile.is_zipfile(io.BytesIO(raw_bytes)):
        with zipfile.ZipFile(io.BytesIO(raw_bytes)) as zf:
            db_member = next((n for n in zf.namelist() if n.lower().endswith(".db")), None)
            if not db_member:
                raise ValueError("ZIP archive does not contain a .db database file.")
            db_bytes = zf.read(db_member)
            STORAGE_PATH.mkdir(parents=True, exist_ok=True)
            for name in zf.namelist():
                if name == db_member or name.endswith("/") or not name.lower().startswith("dicom/"):
                    continue
                rel = Path(name).relative_to("dicom")
                dest_dcm = (STORAGE_PATH / rel).resolve()
                if STORAGE_PATH.resolve() not in dest_dcm.parents and dest_dcm != STORAGE_PATH.resolve():
                    continue
                dest_dcm.parent.mkdir(parents=True, exist_ok=True)
                if not dest_dcm.exists():
                    dest_dcm.write_bytes(zf.read(name))
                path_remap[rel.as_posix()] = str(dest_dcm)
                extracted_dicoms += 1

    if not db_bytes.startswith(b"SQLite format 3\x00"):
        raise ValueError("Invalid SQLite database file (.db or full backup .zip required).")

    DATABASES_DIR.mkdir(parents=True, exist_ok=True)
    stem = "".join(ch if ch.isalnum() or ch in ("-", "_") else "_" for ch in Path(filename).stem).strip("_") or "imported_db"
    dest = (DATABASES_DIR / f"{stem}.db").resolve()
    # Never overlap/overwrite existing database files
    counter = 1
    while dest.exists() or dest == DB_FILE_PATH.resolve() or dest == get_active_db_path().resolve():
        dest = (DATABASES_DIR / f"{stem}_{counter}.db").resolve()
        counter += 1

    dest.write_bytes(db_bytes)
    try:
        c = sqlite3.connect(str(dest))
        c.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()
        if path_remap:
            rows = c.execute("SELECT sop_instance_uid, file_path FROM instances").fetchall()
            for sop_uid, old_fp in rows:
                norm = str(old_fp or "").replace("\\", "/")
                for rel_key, new_fp in path_remap.items():
                    if norm.endswith(rel_key):
                        c.execute("UPDATE instances SET file_path = ? WHERE sop_instance_uid = ?", (new_fp, sop_uid))
                        break
            c.commit()
        c.close()
    except Exception as exc:
        dest.unlink(missing_ok=True)
        raise ValueError(f"Corrupted SQLite database: {exc}")

    return {
        "id": dest.name,
        "name": dest.name,
        "size_kb": round(len(db_bytes) / 1024.0, 1),
        "images_restored": extracted_dicoms,
    }


def backup_full_package_bytes(db_id: str | None = None) -> tuple[str, bytes]:
    import io
    import zipfile
    from app.config import STORAGE_PATH

    if db_id:
        db_name, db_bytes = backup_database_by_id_bytes(db_id)
    else:
        db_name, db_bytes = backup_active_database_bytes()

    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("database.db", db_bytes)
        if STORAGE_PATH.exists():
            for p in STORAGE_PATH.rglob("*"):
                if p.is_file():
                    rel = p.relative_to(STORAGE_PATH).as_posix()
                    zf.write(p, arcname=f"dicom/{rel}")

    zip_name = f"{Path(db_name).stem}_FULL_WITH_IMAGES.zip"
    return zip_name, buf.getvalue()


def switch_database(db_id: str) -> Path:
    if db_id == "__default__":
        target = DB_FILE_PATH.resolve()
    else:
        safe_name = Path(db_id).name
        target = (DATABASES_DIR / safe_name).resolve()
    if not target.exists() or not target.is_file():
        raise FileNotFoundError("Selected database not found.")
    set_active_db_path(target)
    init_db()
    return target


def list_auth_logs_paginated(page: int = 1, page_size: int = 20) -> dict[str, Any]:
    safe_page = max(1, int(page))
    safe_size = max(1, min(200, int(page_size)))
    offset = (safe_page - 1) * safe_size
    with get_conn() as conn:
        total_row = conn.execute("SELECT COUNT(*) AS cnt FROM auth_logs").fetchone()
        total = int(total_row["cnt"]) if total_row else 0
        rows = conn.execute(
            "SELECT * FROM auth_logs ORDER BY id DESC LIMIT ? OFFSET ?",
            (safe_size, offset),
        ).fetchall()
    total_pages = max(1, (total + safe_size - 1) // safe_size)
    return {
        "items": [dict(r) for r in rows],
        "total": total,
        "page": safe_page,
        "page_size": safe_size,
        "total_pages": total_pages,
    }


def backup_database_by_id_bytes(db_id: str) -> tuple[str, bytes]:
    import tempfile

    if db_id == "__default__" or not db_id:
        src_path = DB_FILE_PATH.resolve()
    else:
        safe_name = Path(db_id).name
        src_path = (DATABASES_DIR / safe_name).resolve()
    if not src_path.exists() or not src_path.is_file():
        raise FileNotFoundError("Selected database not found.")

    with tempfile.NamedTemporaryFile(suffix=".db", delete=False) as tf:
        tmp_path = Path(tf.name)
    try:
        src_conn = sqlite3.connect(str(src_path))
        dst_conn = sqlite3.connect(str(tmp_path))
        with dst_conn:
            src_conn.backup(dst_conn)
        dst_conn.close()
        src_conn.close()
        data = tmp_path.read_bytes()
    finally:
        if tmp_path.exists():
            tmp_path.unlink(missing_ok=True)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")
    return f"{src_path.stem}_backup_{stamp}.db", data


def _hash_master_secret(secret: str, salt_hex: str | None = None) -> str:
    import hashlib
    import secrets as _secrets

    salt = bytes.fromhex(salt_hex) if salt_hex else _secrets.token_bytes(16)
    digest = hashlib.pbkdf2_hmac("sha256", secret.encode("utf-8"), salt, 120_000)
    return f"{salt.hex()}:{digest.hex()}"


def _verify_master_secret(secret: str, stored: str) -> bool:
    import hashlib
    import hmac

    if ":" not in stored:
        return False
    salt_hex, digest_hex = stored.split(":", 1)
    try:
        salt = bytes.fromhex(salt_hex)
    except ValueError:
        return False
    expected = hashlib.pbkdf2_hmac("sha256", secret.encode("utf-8"), salt, 120_000).hex()
    return hmac.compare_digest(expected, digest_hex)


def get_app_setting(key: str, default: str = "") -> str:
    with get_conn() as conn:
        row = conn.execute("SELECT value FROM app_settings WHERE key = ?", (key,)).fetchone()
        return str(row["value"]) if row and row["value"] is not None else default


def set_app_setting(key: str, value: str) -> None:
    with get_conn() as conn:
        conn.execute(
            """
            INSERT INTO app_settings (key, value) VALUES (?, ?)
            ON CONFLICT(key) DO UPDATE SET value = excluded.value
            """,
            (key, value),
        )


def verify_db_manager_master_password(password: str) -> bool:
    stored = get_app_setting("db_manager_master_hash", "").strip()
    if not stored:
        stored = _hash_master_secret("CliniView@786")
        set_app_setting("db_manager_master_hash", stored)
    return _verify_master_secret(password, stored)


def set_db_manager_master_password(new_password: str) -> None:
    if len(new_password) < 6:
        raise ValueError("Master password must be at least 6 characters.")
    set_app_setting("db_manager_master_hash", _hash_master_secret(new_password))


def delete_database_by_id(db_id: str) -> str:
    if not db_id or db_id == "__default__":
        raise ValueError("The default primary database cannot be deleted.")
    safe_name = Path(db_id).name
    target = (DATABASES_DIR / safe_name).resolve()
    if DATABASES_DIR.resolve() not in target.parents:
        raise ValueError("Invalid database path.")
    if not target.exists() or not target.is_file():
        raise FileNotFoundError("Selected database not found.")
    if target == get_active_db_path().resolve():
        raise ValueError("Cannot delete the currently active database. Switch to another database first.")
    target.unlink()
    return safe_name


def add_dbm_security_log(event: str, ip_address: str = "", details: str = "") -> None:
    with get_conn() as conn:
        conn.execute(
            """
            INSERT INTO db_manager_security_logs (timestamp, event, ip_address, details)
            VALUES (?, ?, ?, ?)
            """,
            (_utc_now(), event, ip_address, details),
        )


def list_dbm_security_logs(limit: int = 100) -> list[dict[str, Any]]:
    with get_conn() as conn:
        rows = conn.execute(
            "SELECT * FROM db_manager_security_logs ORDER BY id DESC LIMIT ?",
            (max(1, min(500, int(limit))),),
        ).fetchall()
        return [dict(r) for r in rows]


DEFAULT_REPORT_LAYOUT: dict[str, Any] = {
    "header_mode": "both",          # both | name_only | logo_only | none
    "header_align": "left",         # left | center | right
    "show_header_line": True,
    "show_barcode": True,
    "patient_layout": "classic_split",  # classic_split | boxed_grid | compact_banner | stacked_cards | minimal_clean | barcode_right
    "consultant_position": "both",  # top | bottom | both
    "consultant_align": "right",    # left | center | right
}


def get_report_layout_config() -> dict[str, Any]:
    raw = get_app_setting("report_layout_config", "").strip()
    if not raw:
        return dict(DEFAULT_REPORT_LAYOUT)
    try:
        parsed = json.loads(raw)
        if isinstance(parsed, dict):
            return {**DEFAULT_REPORT_LAYOUT, **parsed}
    except Exception:
        pass
    return dict(DEFAULT_REPORT_LAYOUT)


def save_report_layout_config(cfg: dict[str, Any]) -> dict[str, Any]:
    merged = {**DEFAULT_REPORT_LAYOUT, **{k: v for k, v in cfg.items() if k in DEFAULT_REPORT_LAYOUT}}
    set_app_setting("report_layout_config", json.dumps(merged))
    return merged


def get_user_sync_state(username: str) -> dict[str, Any]:
    raw = get_app_setting(f"user_sync_{username.strip().lower()}", "").strip()
    if not raw:
        return {}
    try:
        return json.loads(raw)
    except Exception:
        return {}


def save_user_sync_state(username: str, state_data: dict[str, Any]) -> dict[str, Any]:
    payload = {
        "study_uid": str(state_data.get("study_uid") or ""),
        "sop_uid": str(state_data.get("sop_uid") or ""),
        "frame_index": int(state_data.get("frame_index") or 0),
        "updated_at": _utc_now(),
    }
    set_app_setting(f"user_sync_{username.strip().lower()}", json.dumps(payload))
    return payload.rowcount > 0


# --- Messaging & Report Delivery Config (Email, Telegram, WhatsApp) ---

DEFAULT_MESSAGING_CONFIG: dict[str, Any] = {
    "smtp_host": "",
    "smtp_port": 587,
    "smtp_user": "",
    "smtp_password": "",
    "smtp_from": "",
    "smtp_tls": True,
    "telegram_bot_token": "",
    "telegram_default_chat_id": "",
    "whatsapp_provider": "wa_web_link",
    "whatsapp_phone_number_id": "",
    "whatsapp_access_token": "",
}


def get_messaging_config() -> dict[str, Any]:
    with get_conn() as conn:
        row = conn.execute(
            "SELECT value FROM app_settings WHERE key = 'messaging_config'"
        ).fetchone()
    cfg = dict(DEFAULT_MESSAGING_CONFIG)
    if row:
        try:
            cfg.update(json.loads(row["value"]))
        except Exception:
            pass
    return cfg


def save_messaging_config(data: dict[str, Any]) -> dict[str, Any]:
    cur = get_messaging_config()
    for k in DEFAULT_MESSAGING_CONFIG:
        if k in data and data[k] is not None:
            # Keep existing secret if masked or empty password wasn't changed intentionally
            if k in ("smtp_password", "whatsapp_access_token", "telegram_bot_token") and data[k] == "********":
                continue
            cur[k] = data[k]
    with get_conn() as conn:
        conn.execute(
            """
            INSERT INTO app_settings (key, value) VALUES ('messaging_config', ?)
            ON CONFLICT(key) DO UPDATE SET value = excluded.value
            """,
            (json.dumps(cur),),
        )
    return cur


# --- Database Backup, Non-Overlapping Import & Switching ---

def backup_active_database_bytes() -> tuple[str, bytes]:
    import tempfile

    src_path = get_active_db_path()
    with tempfile.NamedTemporaryFile(suffix=".db", delete=False) as tf:
        tmp_path = Path(tf.name)
    try:
        src_conn = sqlite3.connect(str(src_path))
        dst_conn = sqlite3.connect(str(tmp_path))
        with dst_conn:
            src_conn.backup(dst_conn)
        dst_conn.close()
        src_conn.close()
        data = tmp_path.read_bytes()
    finally:
        if tmp_path.exists():
            tmp_path.unlink(missing_ok=True)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")
    return f"{src_path.stem}_backup_{stamp}.db", data


def list_available_databases() -> list[dict[str, Any]]:
    active = get_active_db_path().resolve()
    candidates: list[Path] = []
    if DB_FILE_PATH.exists():
        candidates.append(DB_FILE_PATH.resolve())
    DATABASES_DIR.mkdir(parents=True, exist_ok=True)
    for p in sorted(DATABASES_DIR.glob("*.db")):
        rp = p.resolve()
        if rp not in candidates:
            candidates.append(rp)

    out: list[dict[str, Any]] = []
    for p in candidates:
        st = p.stat()
        out.append(
            {
                "id": p.name if p.parent == DATABASES_DIR else "__default__",
                "name": p.name,
                "size_kb": round(st.st_size / 1024.0, 1),
                "modified_at": datetime.fromtimestamp(st.st_mtime, timezone.utc).isoformat(timespec="seconds"),
                "is_active": p == active,
            }
        )
    return out


def import_database_bytes(filename: str, raw_bytes: bytes) -> dict[str, Any]:
    import io
    import zipfile
    from app.config import STORAGE_PATH

    db_bytes = raw_bytes
    extracted_dicoms = 0
    path_remap: dict[str, str] = {}

    if filename.lower().endswith(".zip") or zipfile.is_zipfile(io.BytesIO(raw_bytes)):
        with zipfile.ZipFile(io.BytesIO(raw_bytes)) as zf:
            db_member = next((n for n in zf.namelist() if n.lower().endswith(".db")), None)
            if not db_member:
                raise ValueError("ZIP archive does not contain a .db database file.")
            db_bytes = zf.read(db_member)
            STORAGE_PATH.mkdir(parents=True, exist_ok=True)
            for name in zf.namelist():
                if name == db_member or name.endswith("/") or not name.lower().startswith("dicom/"):
                    continue
                rel = Path(name).relative_to("dicom")
                dest_dcm = (STORAGE_PATH / rel).resolve()
                if STORAGE_PATH.resolve() not in dest_dcm.parents and dest_dcm != STORAGE_PATH.resolve():
                    continue
                dest_dcm.parent.mkdir(parents=True, exist_ok=True)
                if not dest_dcm.exists():
                    dest_dcm.write_bytes(zf.read(name))
                path_remap[rel.as_posix()] = str(dest_dcm)
                extracted_dicoms += 1

    if not db_bytes.startswith(b"SQLite format 3\x00"):
        raise ValueError("Invalid SQLite database file (.db or full backup .zip required).")

    DATABASES_DIR.mkdir(parents=True, exist_ok=True)
    stem = "".join(ch if ch.isalnum() or ch in ("-", "_") else "_" for ch in Path(filename).stem).strip("_") or "imported_db"
    dest = (DATABASES_DIR / f"{stem}.db").resolve()
    # Never overlap/overwrite existing database files
    counter = 1
    while dest.exists() or dest == DB_FILE_PATH.resolve() or dest == get_active_db_path().resolve():
        dest = (DATABASES_DIR / f"{stem}_{counter}.db").resolve()
        counter += 1

    dest.write_bytes(db_bytes)
    try:
        c = sqlite3.connect(str(dest))
        c.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()
        if path_remap:
            rows = c.execute("SELECT sop_instance_uid, file_path FROM instances").fetchall()
            for sop_uid, old_fp in rows:
                norm = str(old_fp or "").replace("\\", "/")
                for rel_key, new_fp in path_remap.items():
                    if norm.endswith(rel_key):
                        c.execute("UPDATE instances SET file_path = ? WHERE sop_instance_uid = ?", (new_fp, sop_uid))
                        break
            c.commit()
        c.close()
    except Exception as exc:
        dest.unlink(missing_ok=True)
        raise ValueError(f"Corrupted SQLite database: {exc}")

    return {
        "id": dest.name,
        "name": dest.name,
        "size_kb": round(len(db_bytes) / 1024.0, 1),
        "images_restored": extracted_dicoms,
    }


def backup_full_package_bytes(db_id: str | None = None) -> tuple[str, bytes]:
    import io
    import zipfile
    from app.config import STORAGE_PATH

    if db_id:
        db_name, db_bytes = backup_database_by_id_bytes(db_id)
    else:
        db_name, db_bytes = backup_active_database_bytes()

    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("database.db", db_bytes)
        if STORAGE_PATH.exists():
            for p in STORAGE_PATH.rglob("*"):
                if p.is_file():
                    rel = p.relative_to(STORAGE_PATH).as_posix()
                    zf.write(p, arcname=f"dicom/{rel}")

    zip_name = f"{Path(db_name).stem}_FULL_WITH_IMAGES.zip"
    return zip_name, buf.getvalue()


def switch_database(db_id: str) -> Path:
    if db_id == "__default__":
        target = DB_FILE_PATH.resolve()
    else:
        safe_name = Path(db_id).name
        target = (DATABASES_DIR / safe_name).resolve()
    if not target.exists() or not target.is_file():
        raise FileNotFoundError("Selected database not found.")
    set_active_db_path(target)
    init_db()
    return target


def list_auth_logs_paginated(page: int = 1, page_size: int = 20) -> dict[str, Any]:
    safe_page = max(1, int(page))
    safe_size = max(1, min(200, int(page_size)))
    offset = (safe_page - 1) * safe_size
    with get_conn() as conn:
        total_row = conn.execute("SELECT COUNT(*) AS cnt FROM auth_logs").fetchone()
        total = int(total_row["cnt"]) if total_row else 0
        rows = conn.execute(
            "SELECT * FROM auth_logs ORDER BY id DESC LIMIT ? OFFSET ?",
            (safe_size, offset),
        ).fetchall()
    total_pages = max(1, (total + safe_size - 1) // safe_size)
    return {
        "items": [dict(r) for r in rows],
        "total": total,
        "page": safe_page,
        "page_size": safe_size,
        "total_pages": total_pages,
    }


def backup_database_by_id_bytes(db_id: str) -> tuple[str, bytes]:
    import tempfile

    if db_id == "__default__" or not db_id:
        src_path = DB_FILE_PATH.resolve()
    else:
        safe_name = Path(db_id).name
        src_path = (DATABASES_DIR / safe_name).resolve()
    if not src_path.exists() or not src_path.is_file():
        raise FileNotFoundError("Selected database not found.")

    with tempfile.NamedTemporaryFile(suffix=".db", delete=False) as tf:
        tmp_path = Path(tf.name)
    try:
        src_conn = sqlite3.connect(str(src_path))
        dst_conn = sqlite3.connect(str(tmp_path))
        with dst_conn:
            src_conn.backup(dst_conn)
        dst_conn.close()
        src_conn.close()
        data = tmp_path.read_bytes()
    finally:
        if tmp_path.exists():
            tmp_path.unlink(missing_ok=True)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")
    return f"{src_path.stem}_backup_{stamp}.db", data


def _hash_master_secret(secret: str, salt_hex: str | None = None) -> str:
    import hashlib
    import secrets as _secrets

    salt = bytes.fromhex(salt_hex) if salt_hex else _secrets.token_bytes(16)
    digest = hashlib.pbkdf2_hmac("sha256", secret.encode("utf-8"), salt, 120_000)
    return f"{salt.hex()}:{digest.hex()}"


def _verify_master_secret(secret: str, stored: str) -> bool:
    import hashlib
    import hmac

    if ":" not in stored:
        return False
    salt_hex, digest_hex = stored.split(":", 1)
    try:
        salt = bytes.fromhex(salt_hex)
    except ValueError:
        return False
    expected = hashlib.pbkdf2_hmac("sha256", secret.encode("utf-8"), salt, 120_000).hex()
    return hmac.compare_digest(expected, digest_hex)


def get_app_setting(key: str, default: str = "") -> str:
    with get_conn() as conn:
        row = conn.execute("SELECT value FROM app_settings WHERE key = ?", (key,)).fetchone()
        return str(row["value"]) if row and row["value"] is not None else default


def set_app_setting(key: str, value: str) -> None:
    with get_conn() as conn:
        conn.execute(
            """
            INSERT INTO app_settings (key, value) VALUES (?, ?)
            ON CONFLICT(key) DO UPDATE SET value = excluded.value
            """,
            (key, value),
        )


def verify_db_manager_master_password(password: str) -> bool:
    stored = get_app_setting("db_manager_master_hash", "").strip()
    if not stored:
        stored = _hash_master_secret("CliniView@786")
        set_app_setting("db_manager_master_hash", stored)
    return _verify_master_secret(password, stored)


def set_db_manager_master_password(new_password: str) -> None:
    if len(new_password) < 6:
        raise ValueError("Master password must be at least 6 characters.")
    set_app_setting("db_manager_master_hash", _hash_master_secret(new_password))


def delete_database_by_id(db_id: str) -> str:
    if not db_id or db_id == "__default__":
        raise ValueError("The default primary database cannot be deleted.")
    safe_name = Path(db_id).name
    target = (DATABASES_DIR / safe_name).resolve()
    if DATABASES_DIR.resolve() not in target.parents:
        raise ValueError("Invalid database path.")
    if not target.exists() or not target.is_file():
        raise FileNotFoundError("Selected database not found.")
    if target == get_active_db_path().resolve():
        raise ValueError("Cannot delete the currently active database. Switch to another database first.")
    target.unlink()
    return safe_name


def add_dbm_security_log(event: str, ip_address: str = "", details: str = "") -> None:
    with get_conn() as conn:
        conn.execute(
            """
            INSERT INTO db_manager_security_logs (timestamp, event, ip_address, details)
            VALUES (?, ?, ?, ?)
            """,
            (_utc_now(), event, ip_address, details),
        )


def list_dbm_security_logs(limit: int = 100) -> list[dict[str, Any]]:
    with get_conn() as conn:
        rows = conn.execute(
            "SELECT * FROM db_manager_security_logs ORDER BY id DESC LIMIT ?",
            (max(1, min(500, int(limit))),),
        ).fetchall()
        return [dict(r) for r in rows]


DEFAULT_REPORT_LAYOUT: dict[str, Any] = {
    "header_mode": "both",          # both | name_only | logo_only | none
    "header_align": "left",         # left | center | right
    "show_header_line": True,
    "show_barcode": True,
    "patient_layout": "classic_split",  # classic_split | boxed_grid | compact_banner | stacked_cards | minimal_clean | barcode_right
    "consultant_position": "both",  # top | bottom | both
    "consultant_align": "right",    # left | center | right
}


def get_report_layout_config() -> dict[str, Any]:
    raw = get_app_setting("report_layout_config", "").strip()
    if not raw:
        return dict(DEFAULT_REPORT_LAYOUT)
    try:
        parsed = json.loads(raw)
        if isinstance(parsed, dict):
            return {**DEFAULT_REPORT_LAYOUT, **parsed}
    except Exception:
        pass
    return dict(DEFAULT_REPORT_LAYOUT)


def save_report_layout_config(cfg: dict[str, Any]) -> dict[str, Any]:
    merged = {**DEFAULT_REPORT_LAYOUT, **{k: v for k, v in cfg.items() if k in DEFAULT_REPORT_LAYOUT}}
    set_app_setting("report_layout_config", json.dumps(merged))
    return merged


def get_user_sync_state(username: str) -> dict[str, Any]:
    raw = get_app_setting(f"user_sync_{username.strip().lower()}", "").strip()
    if not raw:
        return {}
    try:
        return json.loads(raw)
    except Exception:
        return {}


def save_user_sync_state(username: str, state_data: dict[str, Any]) -> dict[str, Any]:
    payload = {
        "study_uid": str(state_data.get("study_uid") or ""),
        "sop_uid": str(state_data.get("sop_uid") or ""),
        "frame_index": int(state_data.get("frame_index") or 0),
        "updated_at": _utc_now(),
    }
    set_app_setting(f"user_sync_{username.strip().lower()}", json.dumps(payload))
    return payload
