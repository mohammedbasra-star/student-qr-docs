from pathlib import Path
from pydantic_settings import BaseSettings, SettingsConfigDict

BASE_DIR = Path(__file__).resolve().parent.parent


class Settings(BaseSettings):
    DATABASE_URL: str = f"sqlite:///{BASE_DIR / 'data' / 'app.db'}"
    SECRET_KEY: str = "dev-secret-key-change-in-production"
    QR_SIGNING_KEY: str = "dev-qr-signing-key-change-in-production"
    BASE_URL: str = "http://127.0.0.1:8000"
    INSTITUTION_NAME: str = "الجامعة الوطنية للعلوم والتكنولوجيا - ذي قار"
    DOCUMENT_TITLE: str = "وثيقة تأييد طالب"
    MAX_BATCH_SIZE: int = 500
    GENERATED_DIR: str = str(BASE_DIR / "data" / "generated")
    SESSION_COOKIE_NAME: str = "qr_docs_session"
    LOGIN_MAX_ATTEMPTS: int = 5
    LOGIN_LOCKOUT_SECONDS: int = 300

    model_config = SettingsConfigDict(
        env_file=str(BASE_DIR / ".env"),
        env_file_encoding="utf-8",
        extra="ignore",
    )


settings = Settings()
