"""
DATABASE SESSIONS & CONNECTIONS
This file handles the "Plumbing" of the database.
It sets up the connection pool and provides a way for the app to
open and close sessions (think of a session as a single 'talk' with the database).
"""

from __future__ import annotations

from collections.abc import Generator

# create_engine is the actual connection to the database file or server.
from sqlalchemy import create_engine
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session, sessionmaker

from src.csms.config import get_settings
from src.db.models import Base

settings = get_settings()


def _build_engine() -> Engine:
    """
    Creates the 'Engine' which is the source of connectivity to the database.
    """
    connect_args: dict[str, object] = {}
    
    # SQLite is a simple file-based database. 
    # It requires a special setting 'check_same_thread=False' to work correctly with FastAPI.
    if settings.database_url.startswith("sqlite"):
        connect_args["check_same_thread"] = False
        
    return create_engine(
        settings.database_url,
        future=True,             # Uses the modern SQLAlchemy 2.0 style.
        pool_pre_ping=True,      # Checks if the connection is alive before using it.
        connect_args=connect_args,
    )


# The engine is created once when the app starts.
engine = _build_engine()

# SessionLocal is a 'Factory' for creating new session objects.
# We use this to get a new connection whenever a user visits a page.
SessionLocal = sessionmaker(bind=engine, autoflush=False, autocommit=False, expire_on_commit=False)


def get_db_session() -> Generator[Session, None, None]:
    """
    FastAPI DISPENSER (Dependency Injection).
    This function gives a database session to a route, and 
    makes sure to CLOSE it automatically when the request is finished.
    """
    db = SessionLocal()
    try:
        yield db  # Give the session to the function that needs it.
    finally:
        db.close() # Always close the session to save memory.


def init_db() -> None:
    """
    BOOTSTRAPPER.
    This function looks at our 'models.py' and creates all the tables 
    in the database if they don't already exist.
    """
    Base.metadata.create_all(bind=engine)
