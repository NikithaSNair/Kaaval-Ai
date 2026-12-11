import os
from dotenv import load_dotenv

load_dotenv()


class Settings:
    PROJECT_NAME: str = "ACPIA Backend"
    DATABASE_URL: str = os.getenv("DATABASE_URL", "")
    if not DATABASE_URL:
        raise ValueError("DATABASE_URL must be set")

    ALLOWED_ORIGINS: list[str] = [
        origin.strip()
        for origin in os.getenv("ALLOWED_ORIGINS", "").split(",")
        if origin.strip()
    ]
    MAX_UPLOAD_MB: int = int(os.getenv("MAX_UPLOAD_MB", "200"))
    DATA_DIR: str = os.getenv("DATA_DIR", "./data")
    UPLOAD_DIR: str = os.getenv("UPLOAD_DIR", os.path.join(DATA_DIR, "uploads"))
    ALLOW_EXTERNAL_LLM: bool = (
        os.getenv("ALLOW_EXTERNAL_LLM", "false").strip().lower() == "true"
    )
    JWT_SECRET: str = os.getenv("JWT_SECRET", "dev-insecure-jwt-secret-change-me")
    JWT_ALGORITHM: str = os.getenv("JWT_ALGORITHM", "HS256")
    JWT_EXPIRE_MINUTES: int = int(os.getenv("JWT_EXPIRE_MINUTES", "30"))
    if JWT_EXPIRE_MINUTES < 1:
        raise ValueError("JWT_EXPIRE_MINUTES must be >= 1")
    MFA_CHALLENGE_EXPIRE_MINUTES: int = int(os.getenv("MFA_CHALLENGE_EXPIRE_MINUTES", "5"))
    if MFA_CHALLENGE_EXPIRE_MINUTES < 1:
        raise ValueError("MFA_CHALLENGE_EXPIRE_MINUTES must be >= 1")
    APP_ENV: str = os.getenv("APP_ENV", os.getenv("ENVIRONMENT", "production")).strip().lower()
    ALLOW_DEMO_AUTH: bool = os.getenv("ALLOW_DEMO_AUTH", "false").strip().lower() == "true"
    AUTH_RATE_LIMIT_MAX: int = int(os.getenv("AUTH_RATE_LIMIT_MAX", "10"))
    if AUTH_RATE_LIMIT_MAX < 1:
        raise ValueError("AUTH_RATE_LIMIT_MAX must be >= 1")
    AUTH_RATE_LIMIT_WINDOW_SEC: int = int(os.getenv("AUTH_RATE_LIMIT_WINDOW_SEC", "60"))
    if AUTH_RATE_LIMIT_WINDOW_SEC < 1:
        raise ValueError("AUTH_RATE_LIMIT_WINDOW_SEC must be >= 1")
    AUTH_RATE_LIMIT_MAX_BUCKETS: int = int(os.getenv("AUTH_RATE_LIMIT_MAX_BUCKETS", "10000"))
    if AUTH_RATE_LIMIT_MAX_BUCKETS < 1:
        raise ValueError("AUTH_RATE_LIMIT_MAX_BUCKETS must be >= 1")
    DEMO_OFFICER_EMAIL: str = os.getenv("DEMO_OFFICER_EMAIL", "officer@demo.kaaval.ai").strip().lower()
    DEMO_OFFICER_ID: str = os.getenv("DEMO_OFFICER_ID", "DEMO-001").strip().upper()
    DEMO_OFFICER_PASSWORD: str = os.getenv("DEMO_OFFICER_PASSWORD", "")
    DEMO_OFFICER_TOTP_SECRET: str = os.getenv("DEMO_OFFICER_TOTP_SECRET", "").strip()
    ASR_MODEL_SIZE: str = os.getenv("ASR_MODEL_SIZE", "base")
    ASR_MIN_LOGPROB: float = float(os.getenv("ASR_MIN_LOGPROB", "-1.0"))
    ALLOWED_OFFICER_DOMAINS: list[str] = [
        d.strip().lower()
        for d in os.getenv(
            "ALLOWED_OFFICER_DOMAINS",
            "keralapolice.gov.in,cybercell.keralapolice.gov.in,keralapolice.nic.in",
        ).split(",")
        if d.strip()
    ]

settings = Settings()