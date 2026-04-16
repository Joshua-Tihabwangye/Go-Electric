"""
DATABASE MODELS (THE DATABASE STRUCTURE)
This file tells the computer how to store data in the database.
Each 'Class' here represents a 'Table' in the database (like a sheet in Excel).
Each 'Variable' in the class represents a 'Column' in that table.
"""

from __future__ import annotations

from datetime import datetime
from typing import Optional

# SQLAlchemy is the "Object Relational Mapper" (ORM) we use.
# It lets us talk to the database using Python objects instead of raw SQL code.
from sqlalchemy import DateTime, Enum, Float, ForeignKey, Index, Integer, String, Text
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship

from src.shared.enums import ChargePointConnectionStatus, TransactionStatus
from src.shared.utils import utcnow


class Base(DeclarativeBase):
    """
    Every model class must inherit from 'Base'. 
    It's like the foundation that all our database tables are built on.
    """
    pass


class ChargePoint(Base):
    """
    REPRESENTS A CHARGING STATION (Hardware).
    This table stores information about each physical charger that connects to our system.
    """
    # __tablename__ is the name of the table in the actual database.
    __tablename__ = "charge_points"

    # mapped_column defines a column in the table.
    # primary_key=True means this is the unique ID for each charger.
    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    vendor: Mapped[Optional[str]] = mapped_column(String(128), nullable=True)
    model: Mapped[Optional[str]] = mapped_column(String(128), nullable=True)
    firmware_version: Mapped[Optional[str]] = mapped_column(String(128), nullable=True)
    
    # Enum is a list of fixed choices (like ONLINE or OFFLINE).
    connection_status: Mapped[ChargePointConnectionStatus] = mapped_column(
        Enum(ChargePointConnectionStatus, name="cp_connection_status"),
        default=ChargePointConnectionStatus.OFFLINE,
        nullable=False,
    )
    
    # DateTime stores a date and time.
    last_seen_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, onupdate=utcnow, nullable=False
    )

    # Relationships:
    # These don't exist in the database itself. They are Python "shortcuts"
    # that let us easily find all events or transactions belonging to this charger.
    connector_events: Mapped[list["ConnectorStatusEvent"]] = relationship(
        back_populates="charge_point", cascade="all, delete-orphan"
    )
    transactions: Mapped[list["Transaction"]] = relationship(
        back_populates="charge_point", cascade="all, delete-orphan"
    )
    meter_values: Mapped[list["MeterValue"]] = relationship(
        back_populates="charge_point", cascade="all, delete-orphan"
    )


class ConnectorStatusEvent(Base):
    """
    REPRESENTS A STATUS CHANGE (e.g. "Available", "Charging", "Faulted").
    Every time a charger tells us its status, we save it here.
    """
    __tablename__ = "connector_status_events"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    
    # ForeignKey connects this table to the 'charge_points' table.
    # It says: "This event belongs to charger X".
    charge_point_id: Mapped[str] = mapped_column(ForeignKey("charge_points.id", ondelete="CASCADE"), nullable=False)
    
    connector_id: Mapped[int] = mapped_column(Integer, nullable=False)
    status: Mapped[str] = mapped_column(String(64), nullable=False)
    error_code: Mapped[str] = mapped_column(String(64), nullable=False)
    info: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    event_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)

    # This lets us get the ChargePoint object directly from an event.
    charge_point: Mapped[ChargePoint] = relationship(back_populates="connector_events")


class Transaction(Base):
    """
    REPRESENTS A CHARGING SESSION.
    When a car starts charging, a Transaction is created.
    It tracks how much electricity was used and how long it lasted.
    """
    __tablename__ = "transactions"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    ocpp_transaction_id: Mapped[int] = mapped_column(Integer, nullable=False, index=True)
    charge_point_id: Mapped[str] = mapped_column(ForeignKey("charge_points.id", ondelete="CASCADE"), nullable=False)
    connector_id: Mapped[int] = mapped_column(Integer, nullable=False)
    id_tag: Mapped[str] = mapped_column(String(64), nullable=False)
    meter_start: Mapped[int] = mapped_column(Integer, nullable=False)
    meter_stop: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)
    ended_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    stop_reason: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    status: Mapped[TransactionStatus] = mapped_column(
        Enum(TransactionStatus, name="transaction_status"),
        default=TransactionStatus.ACTIVE,
        nullable=False,
    )

    charge_point: Mapped[ChargePoint] = relationship(back_populates="transactions")
    meter_values: Mapped[list["MeterValue"]] = relationship(back_populates="transaction")


class MeterValue(Base):
    """
    REPRESENTS A SINGLE ELECTRICITY MEASUREMENT.
    Chargers send these every few minutes during a transaction 
    to show how much power is being drawn.
    """
    __tablename__ = "meter_values"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    charge_point_id: Mapped[str] = mapped_column(ForeignKey("charge_points.id", ondelete="CASCADE"), nullable=False)
    transaction_id: Mapped[Optional[int]] = mapped_column(ForeignKey("transactions.id"), nullable=True)
    connector_id: Mapped[int] = mapped_column(Integer, nullable=False)
    measured_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)
    measurand: Mapped[Optional[str]] = mapped_column(String(128), nullable=True)
    unit: Mapped[Optional[str]] = mapped_column(String(32), nullable=True)
    value: Mapped[float] = mapped_column(Float, nullable=False)

    charge_point: Mapped[ChargePoint] = relationship(back_populates="meter_values")
    transaction: Mapped[Optional[Transaction]] = relationship(back_populates="meter_values")


# Indexes are like the Index of a book. They help the database find data 
# much faster without scanning every single row.
Index("ix_tx_cp_ocpp_tx", Transaction.charge_point_id, Transaction.ocpp_transaction_id, unique=True)
Index("ix_status_cp_connector_at", ConnectorStatusEvent.charge_point_id, ConnectorStatusEvent.connector_id)
Index("ix_meter_cp_at", MeterValue.charge_point_id, MeterValue.measured_at)
