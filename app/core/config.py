import os
from pathlib import Path
from typing import Optional, Dict, Any
from dotenv import load_dotenv

load_dotenv(Path(__file__).resolve().parents[2] / ".env", override=False)
load_dotenv(override=False)

def _db_url() -> str:
    url = os.getenv("DB_URL") or os.getenv("DATABASE_URL") or "sqlite:///./local.db"
    if url.startswith("postgres://"):
        url = url.replace("postgres://", "postgresql://", 1)
    return url

def _coalesce(*names: str, default: Optional[str] = None) -> Optional[str]:
    """Return the first non-empty env value among names."""
    for n in names:
        v = os.getenv(n)
        if v not in (None, ""):
            return v
    return default

def _as_int(name: str, default: int) -> int:
    try:
        return int(os.getenv(name, str(default)))
    except Exception:
        return default

def _as_float(name: str, default: float) -> float:
    try:
        return float(os.getenv(name, str(default)))
    except Exception:
        return default

class Settings:
    STEDI_API_KEY = os.getenv("STEDI_API_KEY", "")
    STEDI_PROVIDER_ORG = os.getenv("STEDI_PROVIDER_ORG", "")
    STEDI_PROVIDER_NPI = os.getenv("STEDI_PROVIDER_NPI", "")

    TWILIO_ACCOUNT_SID   = os.getenv("TWILIO_ACCOUNT_SID")
    TWILIO_AUTH_TOKEN    = os.getenv("TWILIO_AUTH_TOKEN")
    TWILIO_PHONE_NUMBER  = os.getenv("TWILIO_PHONE_NUMBER")
    TWILIO_VOICE         = os.getenv("TWILIO_VOICE", "")  # empty = use Twilio account language mapping

    AVAILITY_TOKEN_URL   = os.getenv("AVAILITY_TOKEN_URL", "https://api.availity.com/availity/v1/token")
    AVAILITY_CLIENT_ID   = os.getenv("AVAILITY_CLIENT_ID", "")
    AVAILITY_CLIENT_SECRET = os.getenv("AVAILITY_CLIENT_SECRET", "")
    PROVIDER_NPI         = os.getenv("PROVIDER_NPI", "1912456799")

    HETS_SOAP_URL     = os.getenv("HETS_SOAP_URL", "")
    HETS_TP_ID        = os.getenv("HETS_TP_ID", "")
    HETS_SUBMITTER_ID = os.getenv("HETS_SUBMITTER_ID", "")
    HETS_USERNAME     = os.getenv("HETS_USERNAME", "")
    HETS_PASSWORD     = os.getenv("HETS_PASSWORD", "")
    HETS_SENDER_ID    = os.getenv("HETS_SENDER_ID", "AXIOMH")
    HETS_RECEIVER_ID  = os.getenv("HETS_RECEIVER_ID", "CMS")
    HETS_PROVIDER_NPI = os.getenv("HETS_PROVIDER_NPI", "")
    HETS_TAX_ID       = os.getenv("HETS_TAX_ID", "")
    HETS_PT_THRESHOLD = _as_float("HETS_PT_THRESHOLD", 2600.0)

    PEAK_API_BASE = os.getenv("PEAK_API_BASE", "http://localhost:8080")
    PEAK_INTERNAL_TOKEN = os.getenv("PEAK_INTERNAL_TOKEN", "")

    CRAWL_USER_AGENT = os.getenv("CRAWL_USER_AGENT", "PeakBot/1.0 (+https://axiom.health)")

    FAXPLUS_ACCESS_TOKEN = os.getenv("FAXPLUS_ACCESS_TOKEN")
    FAXPLUS_API_HOST     = os.getenv("FAXPLUS_API_HOST", "https://restapi.fax.plus/v3")

    LLMW_API_KEY = os.getenv("LLMWHISPERER_API_KEY", "")
    LLMW_BASE = os.getenv("LLMWHISPERER_BASE_URL_V2", "")
    
    RESULT_MIN_CONF = float(os.getenv("RESULT_MIN_CONF", "0.85"))
    
    ANTHROPIC_API_KEY   = os.getenv("ANTHROPIC_API_KEY", "")
    CLAUDE_MODEL        = os.getenv("CLAUDE_MODEL", "claude-3-5-sonnet-20240620")
    CLAUDE_MAX_TOKENS   = _as_int("CLAUDE_MAX_TOKENS", 1200)
    CLAUDE_TEMPERATURE  = _as_float("CLAUDE_TEMPERATURE", 0.0)

    DEFAULT_TIMEZONE    = os.getenv("DEFAULT_TIMEZONE", "America/New_York")

    PUBLIC_BASE_URL = os.getenv(
        "PUBLIC_BASE_URL",
        "https://qa-python-axiom-cms-server-b6ed00531ab8.herokuapp.com"
    )

    FRONTEND_BASE_URL = os.getenv(
        "FRONTEND_BASE_URL",
        "https://qa-axiom-health.web.app"
    )

    MAX_UPLOAD_MB = _as_int("MAX_UPLOAD_MB", 15)
    ENV = os.getenv("ENV", "prod")  # 'dev' | 'prod'

    AWS_ACCESS_KEY_ID = os.getenv("AWS_ACCESS_KEY_ID")
    AWS_SECRET_ACCESS_KEY = os.getenv("AWS_SECRET_ACCESS_KEY")
    AWS_REGION = os.getenv("AWS_REGION", "us-east-2")
    S3_BUCKET_NAME = os.getenv("S3_BUCKET_NAME", "qa-axiom2")
    S3_FAX_PDF_PREFIX = os.getenv("S3_FAX_PDF_PREFIX", "fax-pdf")
    
    DB_URL = _db_url()
    DB_POOL_SIZE = _as_int("DB_POOL_SIZE", 2)
    DB_MAX_OVERFLOW = _as_int("DB_MAX_OVERFLOW", 2)
    DB_POOL_TIMEOUT = _as_int("DB_POOL_TIMEOUT", 30)
    DB_POOL_RECYCLE = _as_int("DB_POOL_RECYCLE", 3600)

    def debug_snapshot(self) -> Dict[str, Any]:
        def _mask(value: Optional[str]) -> str:
            return "****" if value else ""

        return {
            "ENV": self.ENV,
            "PUBLIC_BASE_URL": self.PUBLIC_BASE_URL,
            "PEAK_API_BASE": self.PEAK_API_BASE,
            "AVAILITY_TOKEN_URL": self.AVAILITY_TOKEN_URL,
            "PROVIDER_NPI": self.PROVIDER_NPI,
            "CLAUDE_MODEL": self.CLAUDE_MODEL,
            "CLAUDE_MAX_TOKENS": self.CLAUDE_MAX_TOKENS,
            "MAX_UPLOAD_MB": self.MAX_UPLOAD_MB,
            "DB_URL": self.DB_URL,
            "TWILIO_ACCOUNT_SID": _mask(self.TWILIO_ACCOUNT_SID),
            "FAXPLUS_ACCESS_TOKEN": _mask(self.FAXPLUS_ACCESS_TOKEN),
            "ANTHROPIC_API_KEY": _mask(self.ANTHROPIC_API_KEY),
        }

settings = Settings()
DB_URL = settings.DB_URL
