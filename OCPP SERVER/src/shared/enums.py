"""
SHARED ENUMS (FIXED CHOICES)
An Enum (short for Enumeration) is a special way to define a 
fixed list of choices. This prevents typos and makes the code easier to read.
Instead of using the text "online", we use the variable ConnectionStatus.ONLINE.
"""

from __future__ import annotations

from enum import Enum


class ChargePointConnectionStatus(str, Enum):
    """Is the charger currently talking to us?"""
    OFFLINE = "offline"
    ONLINE = "online"


class TransactionStatus(str, Enum):
    """Is the charging session still happening?"""
    ACTIVE = "active"
    COMPLETED = "completed"


class ConnectorStatus(str, Enum):
    """
    Standard OCPP statuses for a charging plug.
    These are defined by the global OCPP 1.6 standard.
    """
    AVAILABLE = "Available"
    PREPARING = "Preparing"
    CHARGING = "Charging"
    SUSPENDED_EVSE = "SuspendedEVSE"
    SUSPENDED_EV = "SuspendedEV"
    FINISHING = "Finishing"
    RESERVED = "Reserved"
    UNAVAILABLE = "Unavailable"
    FAULTED = "Faulted"


class OcppEventType(str, Enum):
    """
    Internal event names used by our 'Event Bus' (megaphone).
    """
    CONNECTED = "connected"
    DISCONNECTED = "disconnected"
    BOOT_NOTIFICATION = "boot_notification"
    HEARTBEAT = "heartbeat"
    AUTHORIZE = "authorize"
    STATUS_NOTIFICATION = "status_notification"
    START_TRANSACTION = "start_transaction"
    METER_VALUES = "meter_values"
    STOP_TRANSACTION = "stop_transaction"
