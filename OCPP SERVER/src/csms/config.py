"""
CONFIGURATION MANAGEMENT
This file handles the "Settings" of the application.
It reads values from your .env file (or your computer's environment)
so that we don't have to hard-code things like secret passwords or 
database URLs directly into the code.
"""

from __future__ import annotations

from dataclasses import dataclass
from functools import lru_cache
import os


@dataclass(frozen=True)
class Settings:
    """
    A 'Dataclass' is a simple way to group related data together.
    Think of 'Settings' as a container for all our configuration values.
    'frozen=True' means once we set these values, they cannot be changed 
    while the app is running (they are "read-only").
    """
    app_name: str
    app_host: str
    app_port: int

    database_url: str
    auto_migrate: bool

    redis_url: str
    redis_channel: str

    ocpp_subprotocol: str
    ocpp_ws_path: str
    heartbeat_interval_seconds: int


def _get_bool(name: str, default: bool) -> bool:
    """
    Helper function to convert environment strings like "True" or "1" 
    into actual Python Boolean values (True/False).
    """
    value = os.getenv(name)
    if value is None:
        return default
    return value.strip().lower() in {"1", "true", "yes", "on"}


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """
    This function creates our Settings object.
    
    @lru_cache means "remember the result". 
    The first time we call this, it reads the .env file. 
    Every time after that, it just gives us the same result instantly
    without reading the file again. This makes the app faster.
    """
    return Settings(
        # os.getenv("KEY", "DEFAULT") looks for "KEY" in your .env file.
        # If it doesn't find it, it uses the "DEFAULT" value.
        app_name=os.getenv("APP_NAME", "ocpp-csms"),
        app_host=os.getenv("APP_HOST", "0.0.0.0"),
        app_port=int(os.getenv("APP_PORT", "8000")),
        database_url=os.getenv("DATABASE_URL", "sqlite:///./ocpp.db"),
        auto_migrate=_get_bool("AUTO_MIGRATE", False),
        redis_url=os.getenv("REDIS_URL", "redis://redis:6379/0"),
        redis_channel=os.getenv("REDIS_CHANNEL", "ocpp.events"),
        ocpp_subprotocol=os.getenv("OCPP_SUBPROTOCOL", "ocpp1.6"),
        ocpp_ws_path=os.getenv("OCPP_WS_PATH", "/ocpp"),
        heartbeat_interval_seconds=int(os.getenv("HEARTBEAT_INTERVAL_SECONDS", "60")),
    )
