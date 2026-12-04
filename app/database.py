from __future__ import annotations

import json
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timezone
from typing import Any

from app.config import DB_FILE_PATH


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
            """
        )


@contextmanager
def get_conn():
    conn = sqlite3.connect(str(DB_FILE_PATH), check_same_thread=False)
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
    with get_conn() as conn:
        query = """
            SELECT s.*,
                   COUNT(i.sop_instance_uid) AS image_count,
                   SUM(CASE WHEN i.number_of_frames > 1 THEN 1 ELSE 0 END) AS cine_count
            FROM studies s
            LEFT JOIN instances i ON s.study_instance_uid = i.study_instance_uid
        """
        params: tuple[Any, ...] = ()
        if search.strip():
            like = f"%{search.strip()}%"
            query += """
                WHERE s.patient_name LIKE ?
                   OR s.patient_id LIKE ?
                   OR s.study_description LIKE ?
                   OR s.accession_number LIKE ?
            """
            params = (like, like, like, like)
        query += " GROUP BY s.study_instance_uid ORDER BY s.updated_at DESC"
        rows = conn.execute(query, params).fetchall()
        return [dict(r) for r in rows]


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
        return cur.rowcount > 0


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
