"""
Run the MFI application.
"""
from app import app, config, logger
from config import is_loopback_host


def _safe_debug():
    """Flask's interactive debugger is remote code execution; never expose it
    on an address that other machines can reach."""
    if not config.DEBUG:
        return False
    if is_loopback_host(config.APP_HOST):
        return True
    logger.error(
        "SECURITY: debug mode was requested with APP_HOST=%s, which is reachable "
        "from the network. Starting with the debugger disabled.", config.APP_HOST)
    app.config['DEBUG'] = False
    app.debug = False
    return False


if __name__ == '__main__':
    debug = _safe_debug()
    logger.info(f"Starting MFI application...")
    logger.info(f"  Host: {config.APP_HOST}")
    logger.info(f"  Port: {config.APP_PORT}")
    logger.info(f"  Debug: {debug}")
    logger.info(f"  Environment: {config.FLASK_ENV}")
    logger.info(f"  HTTPS: {config.APP_HTTPS}")
    logger.info(f"  Waitress: {config.USE_WAITRESS}")
    if config.USE_WAITRESS and not config.APP_HTTPS:
        from waitress import serve
        serve(app, host=config.APP_HOST, port=config.APP_PORT, threads=8)
    else:
        app.run(
            host=config.APP_HOST,
            port=config.APP_PORT,
            debug=debug,
            ssl_context='adhoc' if config.APP_HTTPS else None,
        )
