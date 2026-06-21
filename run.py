"""
Run the MFI application.
"""
# Import routes package FIRST to register all endpoints
import routes

from app import app, config, logger

if __name__ == '__main__':
    logger.info(f"Starting MFI application...")
    logger.info(f"  Host: {config.APP_HOST}")
    logger.info(f"  Port: {config.APP_PORT}")
    logger.info(f"  Debug: {config.DEBUG}")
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
            debug=config.DEBUG,
            ssl_context='adhoc' if config.APP_HTTPS else None,
        )
