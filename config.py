"""
Configuration management with environment variables.
Load from .env file or system environment.
"""
import os
from pathlib import Path
from datetime import timedelta
from dotenv import load_dotenv

# Load environment variables from a company-specific env file when provided.
# Real environment variables (set by start_*.bat or the OS) win over the file,
# so a launcher can select production/Waitress/HTTPS/another port. Set
# MFI_ENV_OVERRIDE=true only if you deliberately want the file to win.
env_file = os.getenv('MFI_ENV_FILE')
env_path = Path(env_file) if env_file else Path(__file__).parent / '.env'
_env_override = os.getenv('MFI_ENV_OVERRIDE', 'false').lower() == 'true'
load_dotenv(env_path, override=_env_override)

_DEFAULT_SECRET_KEYS = {
    '',
    'dev-secret-key-change-in-production',
    'your-secret-key-here-change-in-production',
}


def is_loopback_host(host):
    """True only for addresses that cannot be reached from another machine."""
    return (host or '').strip().lower() in ('127.0.0.1', 'localhost', '::1')


def validate_config(cfg):
    """Refuse to start production with an empty/default session secret."""
    if getattr(cfg, 'FLASK_ENV', '') == 'production' and cfg.FLASK_SECRET_KEY in _DEFAULT_SECRET_KEYS:
        raise RuntimeError(
            'Refusing to start: FLASK_SECRET_KEY is still empty or a default value. '
            'Set a long random secret before running in production.'
        )
    return cfg

class Config:
    """Base configuration."""
    FLASK_SECRET_KEY = os.getenv('FLASK_SECRET_KEY', 'dev-secret-key-change-in-production')
    FLASK_ENV = os.getenv('FLASK_ENV', 'development')
    DEBUG = os.getenv('FLASK_DEBUG', 'False').lower() == 'true'
    
    # Database
    DB_SERVER = os.getenv('DB_SERVER', '.')
    DB_DATABASE = os.getenv('DB_DATABASE', 'MFI')
    DB_DRIVER = os.getenv('DB_DRIVER', 'ODBC Driver 17 for SQL Server')
    DB_TRUSTED_CONNECTION = os.getenv('DB_TRUSTED_CONNECTION', 'True').lower() == 'true'
    DB_USERNAME = os.getenv('DB_USERNAME', '')
    DB_PASSWORD = os.getenv('DB_PASSWORD', '')
    DB_ENCRYPT = os.getenv('DB_ENCRYPT', 'no')
    DB_TRUST_SERVER_CERTIFICATE = os.getenv('DB_TRUST_SERVER_CERTIFICATE', 'yes')
    DB_NETWORK_LIBRARY = os.getenv('DB_NETWORK_LIBRARY', '').strip()

    _network_part = f"Network Library={DB_NETWORK_LIBRARY};" if DB_NETWORK_LIBRARY else ""

    _auth_part = (
        "Trusted_Connection=yes;"
        if DB_TRUSTED_CONNECTION
        else f"UID={DB_USERNAME};PWD={DB_PASSWORD};"
    )
    DB_CONNECTION_STRING = (
        f"Driver={{{DB_DRIVER}}};"
        f"Server={DB_SERVER};"
        f"Database={DB_DATABASE};"
        f"{_network_part}"
        f"{_auth_part}"
        f"TrustServerCertificate={DB_TRUST_SERVER_CERTIFICATE};"
        f"Encrypt={DB_ENCRYPT};"
        "Connect Timeout=30;"
        "ApplicationIntent=ReadWrite;"
    )
    
    # Session & Security
    SESSION_COOKIE_SECURE = os.getenv('SESSION_COOKIE_SECURE', 'False').lower() == 'true'
    SESSION_COOKIE_HTTPONLY = os.getenv('SESSION_COOKIE_HTTPONLY', 'True').lower() == 'true'
    SESSION_COOKIE_SAMESITE = os.getenv('SESSION_COOKIE_SAMESITE', 'Lax')
    SESSION_LIFETIME_MINUTES = int(os.getenv('SESSION_LIFETIME_MINUTES', '60'))
    PERMANENT_SESSION_LIFETIME = timedelta(minutes=int(os.getenv('SESSION_LIFETIME_MINUTES', '60')))
    # Only enable behind a reverse proxy that overwrites X-Forwarded-* headers.
    TRUST_PROXY_HEADERS = os.getenv('TRUST_PROXY_HEADERS', 'False').lower() == 'true'

    # CSRF & Security Policies
    WTF_CSRF_ENABLED = os.getenv('WTF_CSRF_ENABLED', 'True').lower() == 'true'
    WTF_CSRF_TIME_LIMIT = 3600
    CSP_ENABLED = os.getenv('CSP_ENABLED', 'True').lower() == 'true'
    
    # Logging
    LOG_LEVEL = os.getenv('LOG_LEVEL', 'INFO')
    LOG_FILE = os.getenv('LOG_FILE', 'logs/mfi_app.log')
    
    # Application
    APP_NAME = os.getenv('APP_NAME', 'MicroFinance')
    APP_HOST = os.getenv('APP_HOST', '0.0.0.0')
    APP_PORT = int(os.getenv('APP_PORT', '5000'))
    APP_HTTPS = os.getenv('APP_HTTPS', 'False').lower() == 'true'
    USE_WAITRESS = os.getenv('USE_WAITRESS', 'False').lower() == 'true'
    MAX_CONTENT_LENGTH = int(os.getenv('MAX_CONTENT_LENGTH', str(8 * 1024 * 1024)))


class DevelopmentConfig(Config):
    """Development configuration."""
    DEBUG = True
    SESSION_COOKIE_SECURE = False


class ProductionConfig(Config):
    """Production configuration."""
    DEBUG = False
    SESSION_COOKIE_SECURE = True
    FLASK_ENV = 'production'


class TestingConfig(Config):
    """Testing configuration."""
    TESTING = True
    DB_DATABASE = 'MFI_TEST'
    DEBUG = True
    WTF_CSRF_ENABLED = False


def get_config():
    """Get configuration based on environment."""
    env = os.getenv('FLASK_ENV', 'development')
    if env == 'production':
        return validate_config(ProductionConfig())
    elif env == 'testing':
        return TestingConfig()
    return validate_config(DevelopmentConfig())
