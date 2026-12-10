from __future__ import annotations

import json
from pathlib import Path
from pydantic import BaseModel
from pydantic_settings import BaseSettings, SettingsConfigDict


BASE_DIR = Path(__file__).resolve().parent.parent


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=str(BASE_DIR / ".env"),
        env_file_encoding="utf-8",
        extra="ignore",
    )

    WEB_HOST: str = "0.0.0.0"
    WEB_PORT: int = 8080

    DICOM_SCP_AE_TITLE: str = "LOGIQ_WEB_SCP"
    DICOM_SCP_PORT: int = 104
    DICOM_PERMISSIVE_AE: bool = True

    GE_MACHINE_NAME: str = "T2R42602347"
    GE_MACHINE_AE_TITLE: str = "LOGIQ-000000"
    GE_MACHINE_IP: str = "192.168.1.250"
    GE_MACHINE_PORT: int = 104

    STORAGE_DIR: str = "./dicom_storage"
    DB_PATH: str = "./data/dicom_workstation.db"


class RuntimeConfig(BaseModel):
    dicom_scp_ae_title: str = "LOGIQ_WEB_SCP"
    dicom_scp_port: int = 104
    dicom_permissive_ae: bool = True
    ge_machine_name: str = "T2R42602347"
    ge_machine_ae_title: str = "LOGIQ-000000"
    ge_machine_ip: str = "192.168.1.250"
    ge_machine_port: int = 104


settings = Settings()

STORAGE_PATH = (BASE_DIR / settings.STORAGE_DIR).resolve()
DB_FILE_PATH = (BASE_DIR / settings.DB_PATH).resolve()
DATABASES_DIR = (BASE_DIR / "data" / "databases").resolve()
ACTIVE_DB_JSON_PATH = (BASE_DIR / "data" / "active_db.json").resolve()
CONFIG_JSON_PATH = (BASE_DIR / "data" / "runtime_config.json").resolve()

STORAGE_PATH.mkdir(parents=True, exist_ok=True)
DB_FILE_PATH.parent.mkdir(parents=True, exist_ok=True)
DATABASES_DIR.mkdir(parents=True, exist_ok=True)


def get_active_db_path() -> Path:
    if ACTIVE_DB_JSON_PATH.exists():
        try:
            data = json.loads(ACTIVE_DB_JSON_PATH.read_text(encoding="utf-8"))
            p = Path(data.get("db_path", "")).resolve()
            if p.exists() and p.is_file():
                return p
        except Exception:
            pass
    return DB_FILE_PATH


def set_active_db_path(path: Path) -> Path:
    resolved = path.resolve()
    ACTIVE_DB_JSON_PATH.parent.mkdir(parents=True, exist_ok=True)
    ACTIVE_DB_JSON_PATH.write_text(json.dumps({"db_path": str(resolved)}, indent=2), encoding="utf-8")
    return resolved


def load_runtime_config() -> RuntimeConfig:
    if CONFIG_JSON_PATH.exists():
        try:
            data = json.loads(CONFIG_JSON_PATH.read_text(encoding="utf-8"))
            return RuntimeConfig(**data)
        except Exception:
            pass
    cfg = RuntimeConfig(
        dicom_scp_ae_title=settings.DICOM_SCP_AE_TITLE,
        dicom_scp_port=settings.DICOM_SCP_PORT,
        dicom_permissive_ae=settings.DICOM_PERMISSIVE_AE,
        ge_machine_name=settings.GE_MACHINE_NAME,
        ge_machine_ae_title=settings.GE_MACHINE_AE_TITLE,
        ge_machine_ip=settings.GE_MACHINE_IP,
        ge_machine_port=settings.GE_MACHINE_PORT,
    )
    save_runtime_config(cfg)
    return cfg


def save_runtime_config(cfg: RuntimeConfig) -> None:
    CONFIG_JSON_PATH.parent.mkdir(parents=True, exist_ok=True)
    CONFIG_JSON_PATH.write_text(cfg.model_dump_json(indent=2), encoding="utf-8")
