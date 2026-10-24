import os
from datetime import timedelta
from dotenv import load_dotenv

BASE_DIR = os.path.abspath(os.path.dirname(__file__))
load_dotenv(os.path.join(BASE_DIR, ".env"))


def database_url():
    url = os.environ.get("DATABASE_URL", "").strip()
    if not url:
        return "sqlite:///" + os.path.join(BASE_DIR, "instance", "stock.db")
    for prefix in ("postgres://", "postgresql://"):
        if url.startswith(prefix):
            return "postgresql+psycopg2://" + url[len(prefix):]
    return url


class Config:
    DEV_SECRET = "dev-only-secret-change-me"
    APP_ENV = os.environ.get("APP_ENV", "development")
    SECRET_KEY = os.environ.get("SECRET_KEY", DEV_SECRET)
    SQLALCHEMY_DATABASE_URI = database_url()
    SQLALCHEMY_TRACK_MODIFICATIONS = False
    SESSION_COOKIE_HTTPONLY = True
    SESSION_COOKIE_SAMESITE = "Lax"
    SESSION_COOKIE_SECURE = APP_ENV == "production"
    REMEMBER_COOKIE_HTTPONLY = True
    REMEMBER_COOKIE_SECURE = APP_ENV == "production"
    PERMANENT_SESSION_LIFETIME = timedelta(days=14)
    WTF_CSRF_TIME_LIMIT = None
    TIMEZONE = os.environ.get("TIMEZONE", "Asia/Kolkata")
    AI_API_KEY = os.environ.get("ANTHROPIC_API_KEY") or os.environ.get("AI_API_KEY")
    AI_MODEL = os.environ.get("AI_MODEL", "claude-sonnet-5-5")
    AI_API_URL = os.environ.get("AI_API_URL", "https://api.anthropic.com/v1/messages")
    AI_TIMEOUT = float(os.environ.get("AI_TIMEOUT", "12"))
    AI_CONFIRM_MINUTES = 15
    PAGE_SIZE = 50
