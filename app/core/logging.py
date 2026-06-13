import logging
import sys
from app.core.config import settings

def setup_logging():
    """Configures system-wide logging formatting and level."""
    log_level = getattr(logging, settings.LOG_LEVEL.upper(), logging.INFO)
    
    # Configure root logger
    logging.basicConfig(
        level=log_level,
        format="%(asctime)s [%(levelname)s] %(name)s (%(filename)s:%(lineno)d) - %(message)s",
        handlers=[
            logging.StreamHandler(sys.stdout)
        ]
    )
    
    # Set levels for third party verbose logs
    logging.getLogger("uvicorn.access").setLevel(logging.WARNING)
    logging.getLogger("httpx").setLevel(logging.WARNING)
    
    logger = logging.getLogger("slack_kb")
    logger.info(f"Logging initialized at level: {settings.LOG_LEVEL}")
    return logger

logger = logging.getLogger("slack_kb")
