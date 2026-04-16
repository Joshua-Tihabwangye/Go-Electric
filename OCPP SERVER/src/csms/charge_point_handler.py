"""
CORE OCPP MESSAGE HANDLER
This is the most important file for the charging logic.
It defines what the server actually DOES when a charger sends a message.
For example: "If the charger says 'Start Transaction', save it to the database."
"""

from __future__ import annotations

import asyncio
import logging
from typing import Any

# These imports are from the 'ocpp' library which handles the protocol details for us.
from ocpp.routing import on
from ocpp.v16 import ChargePoint as OcppChargePoint
from ocpp.v16 import call_result, datatypes
from ocpp.v16.enums import AuthorizationStatus, RegistrationStatus
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from src.csms.observability import ObservabilityStore
from src.db.models import ChargePoint, ConnectorStatusEvent, MeterValue, Transaction
from src.shared.enums import ChargePointConnectionStatus, OcppEventType, TransactionStatus
from src.shared.utils import parse_ocpp_datetime, to_float, to_int, to_ocpp_datetime, utcnow

logger = logging.getLogger(__name__)


class ChargePointHandler(OcppChargePoint):
    """
    The 'Handler' class is created for every connected charger.
    It contains all the logic for processing messages from that specific charger.
    """
    def __init__(
        self,
        charge_point_id: str,
        websocket: Any,
        session_factory: type[Session] | Any,
        event_bus: Any,
        heartbeat_interval_seconds: int,
        observability: ObservabilityStore | None = None,
    ) -> None:
        # Initialize the base class from the 'ocpp' library.
        super().__init__(charge_point_id, websocket)
        
        # We store these so the handler can talk to the database and event bus.
        self.session_factory = session_factory
        self.event_bus = event_bus
        self.heartbeat_interval_seconds = heartbeat_interval_seconds
        self.observability = observability

    async def on_connect(self) -> None:
        """
        Runs when the charger first connects via WebSocket.
        We mark it as 'ONLINE' in the database.
        """
        logger.info("charge point connected", extra={"charge_point_id": self.id})
        try:
            await self._run_db(self._set_connection_status, ChargePointConnectionStatus.ONLINE)
            await self._publish(
                OcppEventType.CONNECTED.value,
                {"charge_point_id": self.id, "connected_at": to_ocpp_datetime()},
            )
        except Exception:
            # Keep websocket session alive even when persistence path fails.
            logger.exception("on_connect side-effects failed")
            if self.observability is not None:
                self.observability.add_event(
                    "connection.persistence_failed",
                    self.id,
                    "warning",
                    {"stage": "connect"},
                )

    async def on_disconnect(self) -> None:
        """
        Runs when the charger disconnects.
        We mark it as 'OFFLINE' so the dashboard knows it's gone.
        """
        logger.info("charge point disconnected cleanup", extra={"charge_point_id": self.id})
        try:
            await self._run_db(self._set_connection_status, ChargePointConnectionStatus.OFFLINE)
            await self._publish(
                OcppEventType.DISCONNECTED.value,
                {"charge_point_id": self.id, "disconnected_at": to_ocpp_datetime()},
            )
        except Exception:
            logger.exception("on_disconnect side-effects failed")
            if self.observability is not None:
                self.observability.add_event(
                    "connection.persistence_failed",
                    self.id,
                    "warning",
                    {"stage": "disconnect"},
                )

    # --- MESSAGE HANDLERS ---
    # The @on("...") decorator tells the 'ocpp' library:
    # "If a message arrives with this name, run the function below."

    @on("BootNotification")
    async def on_boot_notification(
        self,
        charge_point_model: str,
        charge_point_vendor: str,
        charge_box_serial_number: str | None = None,
        charge_point_serial_number: str | None = None,
        firmware_version: str | None = None,
        iccid: str | None = None,
        imsi: str | None = None,
        meter_serial_number: str | None = None,
        meter_type: str | None = None,
    ) -> call_result.BootNotification:
        """
        BOOT NOTIFICATION: The first message a charger sends when it powers up.
        It introduces itself (vendor, model, etc.).
        """
        logger.info(
            "boot notification received",
            extra={
                "charge_point_id": self.id,
                "vendor": charge_point_vendor,
                "model": charge_point_model,
                "firmware_version": firmware_version,
            },
        )
        del charge_box_serial_number, charge_point_serial_number, iccid, imsi, meter_serial_number, meter_type

        try:
            # Save the charger's details to the database.
            await self._run_db(
                self._upsert_charge_point_from_boot,
                charge_point_vendor,
                charge_point_model,
                firmware_version,
            )

            # Tell the rest of the system about this boot event.
            await self._publish(
                OcppEventType.BOOT_NOTIFICATION.value,
                {
                    "charge_point_id": self.id,
                    "vendor": charge_point_vendor,
                    "model": charge_point_model,
                    "firmware_version": firmware_version,
                },
            )
        except Exception:
            # Keep the protocol alive even if persistence/event publish fails.
            logger.exception("boot notification processing failed")
            if self.observability is not None:
                self.observability.add_event(
                    "boot.persistence_failed",
                    self.id,
                    "warning",
                )

        # Return a 'result' to the charger saying: "We accepted you!"
        logger.info(
            "boot notification accepted",
            extra={
                "charge_point_id": self.id,
                "interval": self.heartbeat_interval_seconds,
                "status": RegistrationStatus.accepted.value,
            },
        )
        if self.observability is not None:
            self.observability.add_event(
                "boot.accepted",
                self.id,
                "info",
                {"interval_seconds": self.heartbeat_interval_seconds},
            )
        return call_result.BootNotification(
            current_time=to_ocpp_datetime(),
            interval=self.heartbeat_interval_seconds,
            status=RegistrationStatus.accepted,
        )

    @on("Heartbeat")
    async def on_heartbeat(self) -> call_result.Heartbeat:
        """
        HEARTBEAT: The charger sends this every few minutes to say "I'm still alive!"
        """
        # Update the 'last_seen_at' timestamp in the DB.
        await self._run_db(self._touch_charge_point)
        if self.observability is not None:
            self.observability.add_event("heartbeat.received", self.id, "info")
        return call_result.Heartbeat(current_time=to_ocpp_datetime())

    @on("Authorize")
    async def on_authorize(self, id_tag: str) -> call_result.Authorize:
        """
        AUTHORIZE: When a user taps their RFID card, the charger asks us if they are allowed.
        """
        # (In a real system, you would check if 'id_tag' is in a whitelist).
        await self._touch_and_publish(
            {"charge_point_id": self.id, "id_tag": id_tag},
            OcppEventType.AUTHORIZE.value,
        )
        if self.observability is not None:
            self.observability.add_event("authorize.accepted", self.id, "info", {"id_tag": id_tag})
        return call_result.Authorize(id_tag_info=datatypes.IdTagInfo(status=AuthorizationStatus.accepted))

    @on("StatusNotification")
    async def on_status_notification(
        self,
        connector_id: int,
        error_code: str,
        status: str,
        timestamp: str | None = None,
        info: str | None = None,
        vendor_id: str | None = None,
        vendor_error_code: str | None = None,
    ) -> call_result.StatusNotification:
        """
        STATUS NOTIFICATION: The charger tells us it has changed state (e.g. "Car Plugged In").
        """
        del vendor_id, vendor_error_code
        # Record this change in our history table.
        await self._run_db(
            self._record_status_notification,
            connector_id,
            error_code,
            status,
            timestamp,
            info,
        )
        if self.observability is not None:
            severity = "critical" if str(status).lower() == "faulted" else "info"
            self.observability.add_event(
                "connector.status",
                self.id,
                severity,
                {"connector_id": connector_id, "status": status, "error_code": error_code},
            )
        return call_result.StatusNotification()

    @on("StartTransaction")
    async def on_start_transaction(
        self,
        connector_id: int,
        id_tag: str,
        meter_start: int,
        timestamp: str,
        reservation_id: int | None = None,
    ) -> call_result.StartTransaction:
        """
        START TRANSACTION: The charging session has begun!
        """
        del reservation_id
        # Create a new 'Transaction' row in the database.
        transaction_id = await self._run_db(
            self._create_transaction,
            connector_id,
            id_tag,
            meter_start,
            timestamp,
        )
        # Inform the system.
        await self._publish(
            OcppEventType.START_TRANSACTION.value,
            {
                "charge_point_id": self.id,
                "connector_id": connector_id,
                "transaction_id": transaction_id,
                "id_tag": id_tag,
                "meter_start": meter_start,
            },
        )
        if self.observability is not None:
            self.observability.add_event(
                "transaction.started",
                self.id,
                "info",
                {"transaction_id": transaction_id, "connector_id": connector_id, "id_tag": id_tag},
                transaction_id=transaction_id,
            )
        # Give the charger a Transaction ID (generated by us) so it can reference it later.
        return call_result.StartTransaction(
            transaction_id=transaction_id,
            id_tag_info=datatypes.IdTagInfo(status=AuthorizationStatus.accepted),
        )

    @on("MeterValues")
    async def on_meter_values(
        self,
        connector_id: int,
        meter_value: list[dict[str, Any]],
        transaction_id: int | None = None,
    ) -> call_result.MeterValues:
        """
        METER VALUES: The charger sends electricity consumption data (kWh, Voltage, etc).
        """
        # Save these readings to our 'meter_values' table.
        saved = await self._run_db(
            self._record_meter_values,
            connector_id,
            meter_value,
            transaction_id,
        )
        if self.observability is not None:
            runtime = self.observability.get_runtime(self.id)
            if isinstance(runtime, dict):
                runtime["last_meter_value_at"] = to_ocpp_datetime()
            self.observability.add_event(
                "meter.values",
                self.id,
                "info",
                {"connector_id": connector_id, "samples_saved": int(saved)},
                transaction_id=transaction_id,
            )
        return call_result.MeterValues()

    @on("StopTransaction")
    async def on_stop_transaction(
        self,
        meter_stop: int,
        timestamp: str,
        transaction_id: int,
        id_tag: str | None = None,
        reason: str | None = None,
        transaction_data: list[dict[str, Any]] | None = None,
    ) -> call_result.StopTransaction:
        """
        STOP TRANSACTION: The charging session has ended.
        """
        del id_tag, transaction_data
        # Update the existing transaction row with the final numbers.
        await self._run_db(
            self._close_transaction,
            transaction_id,
            meter_stop,
            timestamp,
            reason,
        )
        if self.observability is not None:
            self.observability.add_event(
                "transaction.stopped",
                self.id,
                "info",
                {"transaction_id": transaction_id, "reason": reason},
                transaction_id=transaction_id,
            )
        return call_result.StopTransaction(
            id_tag_info=datatypes.IdTagInfo(status=AuthorizationStatus.accepted)
        )

    # --- PRIVATE HELPERS ---

    async def _publish(self, event_type: str, payload: dict[str, Any]) -> None:
        """
        Sends an event to our internal notification system (Redis).
        """
        try:
            await self.event_bus.publish(event_type, payload)
        except Exception:
            logger.exception("failed publishing event to redis")

    async def _run_db(self, func: Any, *args: Any) -> Any:
        """
        FastAPI ASYNC PROTECTOR: 
        Database calls are "blocking" (they take time and stop the code).
        We use 'asyncio.to_thread' to run them in a separate background thread 
        so our main server doesn't freeze while waiting for the database.
        """
        return await asyncio.to_thread(func, *args)

    # --- DATABASE METHODS (Synchronous) ---
    # These functions do the actual SQL work. They are called via _run_db.

    def _set_connection_status(self, status: ChargePointConnectionStatus) -> None:
        """Marks a charger as Online/Offline."""
        with self.session_factory() as session:
            cp = session.get(ChargePoint, self.id)
            if cp is None:
                cp = ChargePoint(id=self.id)
                session.add(cp)
            cp.connection_status = status
            cp.last_seen_at = utcnow()
            session.commit()

    def _touch_charge_point(self) -> None:
        """Updates the 'last seen' time without changing anything else."""
        with self.session_factory() as session:
            cp = session.get(ChargePoint, self.id)
            if cp:
                cp.last_seen_at = utcnow()
                session.commit()

    def _upsert_charge_point_from_boot(self, vendor: str, model: str, firmware_version: str | None) -> None:
        """Create or update charger metadata from BootNotification."""
        with self.session_factory() as session:
            cp = session.get(ChargePoint, self.id)
            if cp is None:
                cp = ChargePoint(id=self.id)
                session.add(cp)
            cp.vendor = vendor
            cp.model = model
            cp.firmware_version = firmware_version
            cp.connection_status = ChargePointConnectionStatus.ONLINE
            cp.last_seen_at = utcnow()
            session.commit()

    async def _touch_and_publish(self, payload: dict[str, Any], event_type: str) -> None:
        """Update liveness timestamp and publish an internal event."""
        await self._run_db(self._touch_charge_point)
        await self._publish(event_type, payload)

    def _record_status_notification(
        self,
        connector_id: int,
        error_code: str,
        status: str,
        timestamp: str | None,
        info: str | None,
    ) -> None:
        """Persist connector status updates from OCPP StatusNotification."""
        event_at = parse_ocpp_datetime(timestamp)
        with self.session_factory() as session:
            cp = session.get(ChargePoint, self.id)
            if cp is None:
                cp = ChargePoint(id=self.id)
                session.add(cp)
            cp.last_seen_at = utcnow()

            session.add(
                ConnectorStatusEvent(
                    charge_point_id=self.id,
                    connector_id=to_int(connector_id),
                    status=str(status),
                    error_code=str(error_code),
                    info=info,
                    event_at=event_at,
                )
            )
            session.commit()

    def _create_transaction(self, connector_id: int, id_tag: str, meter_start: int, timestamp: str) -> int:
        """Creates a new record for a charging session."""
        started_at = parse_ocpp_datetime(timestamp)
        with self.session_factory() as session:
            # We generate a local transaction ID by looking at the last one we saved.
            max_tx_id = session.scalar(
                select(func.max(Transaction.ocpp_transaction_id)).where(Transaction.charge_point_id == self.id)
            )
            next_ocpp_tx_id = (max_tx_id or 0) + 1

            tx = Transaction(
                ocpp_transaction_id=next_ocpp_tx_id,
                charge_point_id=self.id,
                connector_id=connector_id,
                id_tag=id_tag,
                meter_start=to_int(meter_start),
                started_at=started_at,
                status=TransactionStatus.ACTIVE,
            )
            session.add(tx)
            session.commit()
            return next_ocpp_tx_id

    def _record_meter_values(self, connector_id: int, meter_value: list[dict[str, Any]], ocpp_transaction_id: int | None) -> int:
        """Saves electricity readings sent by the charger."""
        with self.session_factory() as session:
            # First, find which Transaction these readings belong to.
            tx_id: int | None = None
            if ocpp_transaction_id is not None:
                tx = session.scalar(
                    select(Transaction).where(
                        Transaction.charge_point_id == self.id,
                        Transaction.ocpp_transaction_id == ocpp_transaction_id,
                    )
                )
                tx_id = tx.id if tx else None

            # Loop through all the samples sent in the message.
            rows_saved = 0
            for entry in meter_value or []:
                entry_ts = entry.get("timestamp") if isinstance(entry, dict) else getattr(entry, "timestamp", None)
                sampled_values = entry.get("sampled_value", []) if isinstance(entry, dict) else getattr(entry, "sampled_value", [])

                measured_at = parse_ocpp_datetime(entry_ts)
                for sampled in sampled_values:
                    if isinstance(sampled, dict):
                        sampled_value = sampled.get("value")
                        sampled_measurand = sampled.get("measurand")
                        sampled_unit = sampled.get("unit")
                    else:
                        sampled_value = getattr(sampled, "value", None)
                        sampled_measurand = getattr(sampled, "measurand", None)
                        sampled_unit = getattr(sampled, "unit", None)
                    # Save a new row in the 'meter_values' table for each sample.
                    session.add(
                        MeterValue(
                            charge_point_id=self.id,
                            transaction_id=tx_id,
                            connector_id=connector_id,
                            measured_at=measured_at,
                            measurand=getattr(sampled_measurand, "value", sampled_measurand),
                            unit=getattr(sampled_unit, "value", sampled_unit),
                            value=to_float(sampled_value),
                        )
                    )
                    rows_saved += 1
            session.commit()
            return rows_saved

    def _close_transaction(self, ocpp_transaction_id: int, meter_stop: int, timestamp: str, reason: str | None) -> None:
        """Finalizes a charging session."""
        with self.session_factory() as session:
            tx = session.scalar(
                select(Transaction).where(
                    Transaction.charge_point_id == self.id,
                    Transaction.ocpp_transaction_id == ocpp_transaction_id,
                )
            )
            if tx is not None:
                tx.meter_stop = to_int(meter_stop)
                tx.ended_at = parse_ocpp_datetime(timestamp)
                tx.stop_reason = reason
                tx.status = TransactionStatus.COMPLETED
                session.commit()
