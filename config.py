import os


DATABASE_URL = os.environ.get(
    "DATABASE_URL", "sqlite:///camps_management.db"
)


class Config:
    SECRET_KEY = os.environ.get("SECRET_KEY", "dev-secret-key-change-me")
    SQLALCHEMY_DATABASE_URI = DATABASE_URL
    SQLALCHEMY_TRACK_MODIFICATIONS = False

    # Give SQLite time to wait for a competing writer instead of failing
    # immediately with "database is locked".
    SQLALCHEMY_ENGINE_OPTIONS = (
        {"connect_args": {"timeout": 15}}
        if DATABASE_URL.startswith("sqlite")
        else {}
    )

    # Queue ETA defaults
    DEFAULT_SERVICE_MINUTES = int(os.environ.get("DEFAULT_SERVICE_MINUTES", "5"))
    ETA_SAMPLE_SIZE = int(os.environ.get("ETA_SAMPLE_SIZE", "20"))
