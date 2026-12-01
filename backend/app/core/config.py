from pathlib import Path
from typing import Any, List, Optional, Union
from pydantic import SecretStr, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    PROJECT_NAME: str = "VixenOne"
    ENV: str = "development"
    API_PORT: int = 8000
    CORS_ORIGINS: Union[List[str], str] = ["http://localhost:5173"]

    # Database
    DATABASE_URL: str = "postgresql+psycopg://vixenone:vixenone@postgres:5432/vixenone"

    # Firebase Auth
    FIREBASE_PROJECT_ID: str = "demo-vixenone"
    FIREBASE_AUTH_EMULATOR_HOST: Optional[str] = None

    # AI / Gemini
    GEMINI_API_KEY: Optional[SecretStr] = None
    GEMINI_MODEL: str = "gemini-3.6-flash"

    # File Storage
    STORAGE_BACKEND: str = "local"
    STORAGE_BUCKET_NAME: Optional[str] = None
    GCS_BUCKET_NAME: Optional[str] = None
    UPLOAD_DIR: str = "/app/uploads"
    DATASET_DIR: str = "/app/dataset"

    # Trial & Lead Notifications (SMTP)
    SMTP_HOST: Optional[str] = None
    SMTP_PORT: int = 587
    SMTP_USERNAME: Optional[str] = None
    SMTP_PASSWORD: Optional[SecretStr] = None
    SMTP_FROM: Optional[str] = None
    LEAD_NOTIFY_TO: Optional[str] = None
    TRIAL_CONSENT_VERSION: str = "2026-12-01"
    TRIAL_ENQUIRY_RATE_LIMIT: int = 5
    TRIAL_ENQUIRY_RATE_WINDOW_SECONDS: int = 600
    TRIAL_ENQUIRY_DUPLICATE_HOURS: int = 24
    TRIAL_ENQUIRY_IP_HINT_DAYS: int = 30
    TRIAL_DAYS: int = 14
    TRIAL_EVALUATION_LIMIT: int = 5
    SUPPORT_EMAIL: str = "hello@webitmore.com"

    @property
    def is_smtp_configured(self) -> bool:
        return bool(self.SMTP_HOST and self.SMTP_FROM and self.LEAD_NOTIFY_TO)

    @property
    def dataset_path(self) -> Path:
        configured = Path(self.DATASET_DIR)
        if configured.is_dir():
            return configured
        backend_dataset = Path(__file__).resolve().parents[2] / "dataset"
        if backend_dataset.is_dir():
            return backend_dataset
        return configured

    @property
    def storage_bucket(self) -> Optional[str]:
        return self.STORAGE_BUCKET_NAME or self.GCS_BUCKET_NAME

    @property
    def is_production(self) -> bool:
        return self.ENV.strip().lower() in ("production", "prod")

    @field_validator("CORS_ORIGINS", mode="before")
    @classmethod
    def assemble_cors_origins(cls, v: Union[str, List[str]]) -> List[str]:
        if isinstance(v, str):
            return [i.strip() for i in v.split(",") if i.strip()]
        return v

    @field_validator("FIREBASE_AUTH_EMULATOR_HOST", mode="before")
    @classmethod
    def assemble_emulator_host(cls, v: Any) -> Optional[str]:
        if v is None:
            return None
        s = str(v).strip()
        return s if s else None

    @field_validator("GEMINI_API_KEY", "SMTP_PASSWORD", mode="before")
    @classmethod
    def assemble_secret_str(cls, v: Any) -> Optional[SecretStr]:
        if v is None:
            return None
        if isinstance(v, SecretStr):
            return v
        s = str(v).strip()
        return SecretStr(s) if s else None

    @field_validator("SMTP_HOST", "SMTP_USERNAME", "SMTP_FROM", "LEAD_NOTIFY_TO", mode="before")
    @classmethod
    def assemble_optional_str(cls, v: Any) -> Optional[str]:
        if v is None:
            return None
        s = str(v).strip()
        return s if s else None

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        case_sensitive=True,
        extra="ignore",
    )


settings = Settings()
