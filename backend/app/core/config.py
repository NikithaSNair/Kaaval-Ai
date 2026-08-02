import os
from dotenv import load_dotenv

load_dotenv()

class Settings:
    PROJECT_NAME: str = "ACPIA Backend"
    DATABASE_URL: str = os.getenv("DATABASE_URL", "sqlite:///./acpia.db")
    UPLOAD_DIR: str = os.getenv("UPLOAD_DIR", "./data/uploads")

settings = Settings()