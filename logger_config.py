"""
Logging configuration for the MFI application.
"""
import logging
import logging.handlers
from pathlib import Path
from config import Config

# Create logs directory if it doesn't exist
log_dir = Path(Config.LOG_FILE).parent
log_dir.mkdir(exist_ok=True)

# Create logger
logger = logging.getLogger('mfi_app')
logger.setLevel(getattr(logging, Config.LOG_LEVEL, logging.INFO))

# Create formatters
detailed_formatter = logging.Formatter(
    '%(asctime)s - %(name)s - %(levelname)s - [%(filename)s:%(lineno)d] - %(message)s'
)
console_formatter = logging.Formatter(
    '%(levelname)s - %(message)s'
)

# File handler with rotation
file_handler = logging.handlers.RotatingFileHandler(
    Config.LOG_FILE,
    maxBytes=10485760,  # 10MB
    backupCount=10
)
file_handler.setLevel(getattr(logging, Config.LOG_LEVEL, logging.INFO))
file_handler.setFormatter(detailed_formatter)

# Console handler
console_handler = logging.StreamHandler()
console_handler.setLevel(logging.WARNING)
console_handler.setFormatter(console_formatter)

# Add handlers to logger
logger.addHandler(file_handler)
logger.addHandler(console_handler)


def get_logger(name=None):
    """Get a logger instance."""
    if name:
        return logging.getLogger(f'mfi_app.{name}')
    return logger


# Log startup info
logger.info(f"Logging initialized - Level: {Config.LOG_LEVEL}, File: {Config.LOG_FILE}")
logger.info(f"Environment: {Config.FLASK_ENV}, Debug: {Config.DEBUG}")
