import logging
import sys
from typing import Optional
from app.core.config import settings


def get_logger(name: str) -> logging.Logger:
    return logging.getLogger(name)


def setup_logging(log_level: Optional[str] = None) -> None:
    level = log_level or ("DEBUG" if settings.ENV == "dev" else "INFO")
    
    formatter = logging.Formatter(
        fmt="%(asctime)s - %(name)s - %(levelname)s - %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S"
    )
    
    console_handler = logging.StreamHandler(sys.stdout)
    console_handler.setFormatter(formatter)
    console_handler.setLevel(level)
    
    root_logger = logging.getLogger()
    root_logger.setLevel(level)
    if not root_logger.handlers:
        root_logger.addHandler(console_handler)
    
    logging.getLogger("uvicorn").setLevel("INFO")
    logging.getLogger("uvicorn.access").setLevel("WARNING" if settings.ENV == "prod" else "INFO")
    logging.getLogger("httpx").setLevel("WARNING")
    logging.getLogger("httpcore").setLevel("WARNING")

