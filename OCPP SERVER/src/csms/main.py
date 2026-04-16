"""
MAIN ENTRY POINT FOR THE CSMS (Central System Management Service)
This file is the "brain" of the application. It creates the FastAPI app, 
sets up the database, and connects all the different parts of the system together.
"""

from __future__ import annotations

from contextlib import asynccontextmanager
import logging
from pathlib import Path

# FastAPI is the framework we use to build our web API.
# It handles web requests (like someone visiting a URL) and returns data.
from fastapi import FastAPI
from fastapi.staticfiles import StaticFiles

# These imports bring in code from other files in our project.
from src.api.routes import router as api_router
from src.csms.config import get_settings
from src.csms.events import RedisEventBus
from src.csms.observability import ObservabilityStore
from src.csms.ocpp_router import router as ocpp_router
from src.db.migrations import upgrade_head
from src.db.sessions import SessionLocal, init_db

# Logging helps us see what the program is doing while it's running.
# We set it to INFO level so we see general progress and errors.
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s [%(name)s] %(message)s",
)
logger = logging.getLogger(__name__)

# Settings pulls in our configuration from the .env file.
settings = get_settings()


@asynccontextmanager
async def lifespan(app: FastAPI):
    """
    The LIFESPAN function handles code that needs to run exactly ONCE 
    when the app starts and ONCE when the app stops.
    It's like the "Setup" and "Cleanup" phases.
    """
    logger.info("application startup starting", extra={"db_url": settings.database_url})
    
    try:
        # 1. Database Setup:
        # We check if 'auto_migrate' is on to automatically update the database structure.
        if settings.auto_migrate:
            try:
                # upgrade_head() runs 'Alembic' migrations to update the DB tables.
                upgrade_head()
                logger.info("applied alembic migrations")
            except Exception:
                # If migrations fail, we fall back to creating tables from scratch.
                logger.exception("alembic migration failed; attempting metadata create_all")
                init_db()
        else:
            logger.info("auto_migrate disabled; running init_db")
            init_db()

        # 2. Event Bus Setup:
        # The Event Bus allows different parts of the app to talk to each other without being directly connected.
        event_bus = RedisEventBus(settings.redis_url, settings.redis_channel)
        try:
            # We try to connect to Redis. If it's not there, we just log a warning.
            await event_bus.connect()
        except Exception:
            logger.warning("redis event bus connection failed; continuing without real-time events")

        # 3. Sharing variables:
        # We store these objects in 'app.state' so other routes can use them later.
        app.state.event_bus = event_bus
        app.state.session_factory = SessionLocal
        app.state.active_connections = {}
        app.state.observability = ObservabilityStore()

        logger.info("application startup complete")
        
        # 'yield' is a special keyword. Everything above it runs at STARTUP.
        # Everything below it runs at SHUTDOWN.
        yield

    except Exception:
        logger.exception("CRITICAL: application failed during startup or shutdown")
        raise
    finally:
        # Cleanup: close the connection to Redis when the app stops.
        if hasattr(app.state, "event_bus"):
            await app.state.event_bus.close()


def create_app() -> FastAPI:
    """
    This function assembles the FastAPI application.
    """
    # Create the main FastAPI instance.
    app = FastAPI(title=settings.app_name, lifespan=lifespan)

    # Static Files:
    # This tells FastAPI where to find CSS, JavaScript, and Images for the frontend.
    # We "mount" them to the /static URL path.
    static_dir = Path(__file__).resolve().parents[1] / "api" / "static"
    app.mount("/static", StaticFiles(directory=str(static_dir)), name="static")

    # Routing:
    # We bring in routes from other files. 
    # 'api_router' handles the web dashboard and normal API calls.
    # 'ocpp_router' handles the special Websocket connections for chargers.
    app.include_router(api_router)
    app.include_router(ocpp_router)
    
    return app


# This is the actual 'app' object that Uvicorn or Gunicorn will run.
app = create_app()
