"""
API & WEB ROUTES
This file defines the "Endpoints" (URLs) for our application.
It handles two types of requests:
1. JSON API: For sending data to the frontend (like charger lists).
2. HTML PAGES: For rendering the browser-based Admin Dashboard.
"""

from __future__ import annotations

import asyncio
from datetime import timedelta
import json
from pathlib import Path
import time
from typing import Any

# APIRouter lets us group related routes together.
# Depends is used for "Dependency Injection" (getting the DB session).
# Request represents the incoming browser request.
from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import HTMLResponse, RedirectResponse, StreamingResponse
from fastapi.templating import Jinja2Templates
from ocpp.v16 import call as ocpp_call, enums as ocpp_enums
from sqlalchemy import desc, func, select
from sqlalchemy.orm import Session

from src.csms.observability import DEFAULT_CONFIG, ObservabilityStore
from src.db.models import ChargePoint, ConnectorStatusEvent, MeterValue, Transaction
from src.db.sessions import get_db_session
from src.shared.enums import ChargePointConnectionStatus, TransactionStatus
from src.shared.utils import to_ocpp_datetime, utcnow

# Create a router. 'tags' help group these in the automatic /docs documentation.
router = APIRouter(tags=["admin"])

# Set up Jinja2: This is the engine that converts our HTML templates into real web pages.
_templates_dir = Path(__file__).resolve().parent / "templates"
templates = Jinja2Templates(directory=str(_templates_dir))


@router.get("/", include_in_schema=False)
def root_redirect() -> RedirectResponse:
    """
    REDIRECT: When someone goes to the home page '/', 
    automatically send them to '/admin'.
    """
    return RedirectResponse(url="/admin", status_code=307)


@router.get("/health")
def health() -> dict[str, str]:
    """
    HEALTH CHECK: A simple endpoint to see if the server is alive.
    """
    return {"status": "ok", "timestamp": to_ocpp_datetime()}


@router.get("/api/charge-points")
def list_charge_points(db: Session = Depends(get_db_session)) -> list[dict[str, str | int | None]]:
    """
    API ENDPOINT: Returns a list of all chargers in JSON format.
    
    'db: Session = Depends(get_db_session)' is FastAPI's MAGIC.
    It automatically calls get_db_session(), gives us a 'db' object,
    and closes the connection when we're done.
    """
    # Query the database for all chargers, newest first.
    rows = db.execute(select(ChargePoint).order_by(desc(ChargePoint.last_seen_at))).scalars().all()

    # Count how many active sessions each charger has.
    active_tx_counts: dict[str, int] = {
        str(row[0]): int(row[1])
        for row in db.execute(
            select(Transaction.charge_point_id, func.count(Transaction.id))
            .where(Transaction.status == TransactionStatus.ACTIVE)
            .group_by(Transaction.charge_point_id)
        ).all()
    }

    # Convert our Database Objects into a flat list of Python dictionaries.
    payload: list[dict[str, str | int | None]] = []
    for cp in rows:
        payload.append(
            {
                "id": cp.id,
                "vendor": cp.vendor,
                "model": cp.model,
                "firmware_version": cp.firmware_version,
                "connection_status": cp.connection_status.value,
                "last_seen_at": cp.last_seen_at.isoformat(),
                "active_transactions": int(active_tx_counts.get(cp.id, 0)),
            }
        )
    return payload


@router.get("/api/transactions")
def list_transactions(db: Session = Depends(get_db_session)) -> list[dict[str, str | int | None]]:
    """
    API ENDPOINT: Returns a list of the 200 most recent charging sessions.
    """
    rows = db.execute(select(Transaction).order_by(desc(Transaction.started_at)).limit(200)).scalars().all()
    return [
        {
            "id": row.id,
            "ocpp_transaction_id": row.ocpp_transaction_id,
            "charge_point_id": row.charge_point_id,
            "connector_id": row.connector_id,
            "id_tag": row.id_tag,
            "meter_start": row.meter_start,
            "meter_stop": row.meter_stop,
            "status": row.status.value,
            "started_at": row.started_at.isoformat(),
            "ended_at": row.ended_at.isoformat() if row.ended_at else None,
            "stop_reason": row.stop_reason,
        }
        for row in rows
    ]


@router.get("/admin/legacy", response_class=HTMLResponse)
def admin_dashboard_legacy(request: Request, db: Session = Depends(get_db_session)) -> HTMLResponse:
    """
    DASHBOARD PAGE: Renders the human-friendly HTML dashboard.
    """
    # Fetch various stats to show at the top of the page.
    charge_points = db.execute(select(ChargePoint).order_by(desc(ChargePoint.last_seen_at))).scalars().all()

    active_sessions = db.scalar(
        select(func.count(Transaction.id)).where(Transaction.status == TransactionStatus.ACTIVE)
    ) or 0

    online_count = db.scalar(
        select(func.count(ChargePoint.id)).where(
            ChargePoint.connection_status == ChargePointConnectionStatus.ONLINE
        )
    ) or 0

    status_events = db.scalar(select(func.count(ConnectorStatusEvent.id))) or 0
    meter_samples = db.scalar(select(func.count(MeterValue.id))) or 0

    # templateResponse takes the 'dashboard.html' file and fills it with our data.
    return templates.TemplateResponse(
        request=request,
        name="dashboard.html",
        context={
            "title": "OCPP 1.6J Admin",
            "charge_points": charge_points,
            "online_count": online_count,
            "active_sessions": active_sessions,
            "status_events": status_events,
            "meter_samples": meter_samples,
            # We even show how many chargers are currently connected via WebSockets!
            "ws_connections": len(request.app.state.active_connections),
        },
    )


@router.get("/admin", response_class=HTMLResponse)
def admin_dashboard(request: Request) -> HTMLResponse:
    return templates.TemplateResponse(
        request=request,
        name="control_plane.html",
        context={
            "title": "OCPP 1.6J Control Plane",
            "selected_cp_id": "",
            "default_config": DEFAULT_CONFIG,
        },
    )


def _observability(request: Request) -> ObservabilityStore:
    return request.app.state.observability


def _to_jsonable(value: Any) -> Any:
    if isinstance(value, (str, int, float, bool)) or value is None:
        return value
    if hasattr(value, "value"):
        return getattr(value, "value")
    if hasattr(value, "isoformat"):
        return value.isoformat()
    if isinstance(value, dict):
        return {str(k): _to_jsonable(v) for k, v in value.items()}
    if isinstance(value, (list, tuple, set)):
        return [_to_jsonable(v) for v in value]
    if hasattr(value, "__dict__"):
        return {str(k): _to_jsonable(v) for k, v in vars(value).items()}
    return str(value)


def _parse_iso(value: str | None) -> Any:
    if not value:
        return None
    normalized = value.replace("Z", "+00:00")
    try:
        from datetime import datetime

        return datetime.fromisoformat(normalized)
    except Exception:
        return None


def _seconds_since(value: str | None) -> float | None:
    dt = _parse_iso(value)
    if dt is None:
        return None
    delta = utcnow() - dt
    return max(0.0, delta.total_seconds())


def _to_int(value: Any, default: int) -> int:
    try:
        return int(value)
    except Exception:
        return default


def _range_to_delta(range_key: str) -> timedelta:
    table = {
        "5m": timedelta(minutes=5),
        "15m": timedelta(minutes=15),
        "1h": timedelta(hours=1),
        "24h": timedelta(hours=24),
    }
    return table.get(range_key, timedelta(minutes=15))


def _heartbeat_expected_interval_seconds(
    store: ObservabilityStore,
    charge_point_id: str,
    runtime: dict[str, Any],
) -> int:
    runtime_expected = runtime.get("expected_heartbeat_interval_seconds")
    if runtime_expected is not None:
        value = _to_int(runtime_expected, 60)
        if value > 0:
            return value
    for item in store.get_config(charge_point_id):
        if str(item.get("key", "")).lower() == "heartbeatinterval":
            value = _to_int(item.get("value"), 60)
            if value > 0:
                return value
    return _to_int(DEFAULT_CONFIG.get("HeartbeatInterval"), 60)


def _heartbeat_metrics(
    store: ObservabilityStore,
    charge_point_id: str,
    runtime: dict[str, Any],
) -> dict[str, Any]:
    expected_interval = _heartbeat_expected_interval_seconds(store, charge_point_id, runtime)
    interval_source = "runtime" if runtime.get("expected_heartbeat_interval_seconds") is not None else "config"
    interval_confidence = "high" if interval_source == "runtime" else "fallback"
    raw_messages = [
        item
        for item in reversed(store.list_messages(limit=4000))
        if item.get("charge_point_id") == charge_point_id and item.get("action") == "Heartbeat"
    ]

    req_times: list[tuple[str, Any]] = []
    pending: dict[str, Any] = {}
    delays: list[float] = []
    last_heartbeat_req_at = runtime.get("last_heartbeat_req_at")
    last_heartbeat_conf_at = runtime.get("last_heartbeat_conf_at")

    for msg in raw_messages:
        msg_ts = _parse_iso(msg.get("timestamp"))
        if msg_ts is None:
            continue
        msg_id = str(msg.get("message_id") or "")
        message_type = str(msg.get("message_type") or "").upper()
        direction = str(msg.get("direction") or "").lower()

        if direction == "incoming":
            req_times.append((str(msg.get("timestamp") or ""), msg_ts))
            last_heartbeat_req_at = msg.get("timestamp") or last_heartbeat_req_at
            if msg_id and message_type == "CALL":
                pending[msg_id] = msg_ts
        elif direction == "outgoing":
            last_heartbeat_conf_at = msg.get("timestamp") or last_heartbeat_conf_at
            if msg_id and message_type in {"CALLRESULT", "CALLERROR"}:
                started = pending.pop(msg_id, None)
                if started is not None:
                    delay = (msg_ts - started).total_seconds()
                    if delay >= 0:
                        delays.append(delay)

    heartbeat_intervals: list[dict[str, Any]] = []
    for idx in range(1, len(req_times)):
        prev_ts = req_times[idx - 1][1]
        current_iso, current_ts = req_times[idx]
        heartbeat_intervals.append(
            {
                "t": current_iso,
                "v": round(max(0.0, (current_ts - prev_ts).total_seconds()), 2),
            }
        )

    last_heartbeat_at = last_heartbeat_req_at or last_heartbeat_conf_at
    heartbeat_age = _seconds_since(last_heartbeat_at)
    missed_heartbeats = 0
    if heartbeat_age is not None and expected_interval > 0:
        missed_heartbeats = max(0, int(heartbeat_age // expected_interval) - 1)

    ws_connected = bool(runtime.get("transport_connected"))
    if not ws_connected:
        heartbeat_state = "disconnected"
    elif heartbeat_age is None:
        heartbeat_state = "warning"
    elif heartbeat_age <= expected_interval * 1.5:
        heartbeat_state = "healthy"
    elif heartbeat_age <= expected_interval * 3:
        heartbeat_state = "warning"
    else:
        heartbeat_state = "stale"

    avg_delay = round(sum(delays) / len(delays), 2) if delays else None
    latest_delay = round(delays[-1], 2) if delays else None

    return {
        "state": heartbeat_state,
        "last_heartbeat_req_at": last_heartbeat_req_at,
        "last_heartbeat_conf_at": last_heartbeat_conf_at,
        "last_heartbeat_at": last_heartbeat_at,
        "heartbeat_age_seconds": round(heartbeat_age, 2) if heartbeat_age is not None else None,
        "expected_interval_seconds": expected_interval,
        "expected_interval_source": interval_source,
        "expected_interval_confidence": interval_confidence,
        "heartbeat_delay_ratio": round((heartbeat_age / expected_interval), 3) if heartbeat_age is not None and expected_interval > 0 else None,
        "missed_heartbeat_count": missed_heartbeats,
        "average_heartbeat_delay_seconds": avg_delay,
        "latest_heartbeat_delay_seconds": latest_delay,
        "heartbeat_interval_timeline": heartbeat_intervals[-60:],
    }


def _registration_state(raw: Any) -> str:
    value = str(raw or "pending").strip().lower()
    if value in {"accepted", "pending", "rejected"}:
        return value
    return "pending"


def _transport_state(runtime: dict[str, Any], websocket_connected: bool) -> str:
    if not websocket_connected:
        return "disconnected"
    ws_health = str(runtime.get("ws_health") or "unknown").lower()
    if ws_health in {"degraded", "warning", "critical"}:
        return "degraded"
    return "connected"


def _build_health_snapshot(
    store: ObservabilityStore,
    charge_point_id: str,
    runtime: dict[str, Any],
    websocket_connected: bool,
    last_seen_at: str | None,
) -> dict[str, Any]:
    heartbeat = _heartbeat_metrics(store, charge_point_id, runtime)
    registration_status = _registration_state(runtime.get("registration_status"))
    heartbeat_state = str(heartbeat.get("state") or "warning")
    transport_state = _transport_state(runtime, websocket_connected)
    last_protocol_activity_seconds = _seconds_since(runtime.get("last_protocol_exchange_at"))
    last_message_at = runtime.get("last_message_at")
    last_message_age = _seconds_since(last_message_at)

    if registration_status != "accepted":
        protocol_state = "pending"
    elif not websocket_connected:
        protocol_state = "disconnected"
    elif heartbeat_state in {"stale", "warning", "healthy"}:
        protocol_state = heartbeat_state
    else:
        protocol_state = "warning"

    if not websocket_connected:
        overall_health_status = "disconnected"
    elif registration_status != "accepted":
        overall_health_status = "pending"
    elif protocol_state == "stale":
        overall_health_status = "stale"
    elif protocol_state == "warning" or transport_state == "degraded":
        overall_health_status = "warning"
    else:
        overall_health_status = "healthy"

    return {
        "cp_id": charge_point_id,
        "websocket_connected": websocket_connected,
        "registration_status": registration_status,
        "last_seen_at": last_seen_at,
        "last_message_at": last_message_at,
        "last_message_age_seconds": round(last_message_age, 2) if last_message_age is not None else None,
        "last_protocol_exchange_at": runtime.get("last_protocol_exchange_at"),
        "last_protocol_activity_seconds": round(last_protocol_activity_seconds, 2) if last_protocol_activity_seconds is not None else None,
        "last_heartbeat_req_at": heartbeat.get("last_heartbeat_req_at"),
        "last_heartbeat_conf_at": heartbeat.get("last_heartbeat_conf_at"),
        "last_heartbeat_at": heartbeat.get("last_heartbeat_at"),
        "expected_heartbeat_interval_seconds": heartbeat.get("expected_interval_seconds"),
        "expected_heartbeat_interval_source": heartbeat.get("expected_interval_source"),
        "expected_heartbeat_interval_confidence": heartbeat.get("expected_interval_confidence"),
        "heartbeat_age_seconds": heartbeat.get("heartbeat_age_seconds"),
        "heartbeat_delay_ratio": heartbeat.get("heartbeat_delay_ratio"),
        "missed_heartbeat_count": heartbeat.get("missed_heartbeat_count"),
        "average_heartbeat_delay_seconds": heartbeat.get("average_heartbeat_delay_seconds"),
        "latest_heartbeat_delay_seconds": heartbeat.get("latest_heartbeat_delay_seconds"),
        "is_stale_heartbeat": heartbeat_state == "stale",
        "reconnect_count": int(runtime.get("reconnect_count", 0)),
        "disconnect_count": int(runtime.get("disconnect_count", 0)),
        "command_timeout_count": int(runtime.get("command_timeout_count", 0)),
        "protocol_error_count": int(runtime.get("protocol_error_count", 0)),
        "message_failure_count": int(runtime.get("message_failure_count", 0)),
        "latency_ms": runtime.get("ws_latency_ms"),
        "transport_state": transport_state,
        "protocol_state": protocol_state,
        "overall_health_status": overall_health_status,
        "heartbeat": heartbeat,
    }


def _connector_statuses_for_cp(db: Session, charge_point_id: str) -> list[dict[str, Any]]:
    rows = db.execute(
        select(ConnectorStatusEvent)
        .where(ConnectorStatusEvent.charge_point_id == charge_point_id)
        .order_by(desc(ConnectorStatusEvent.event_at))
    ).scalars().all()
    by_connector: dict[int, ConnectorStatusEvent] = {}
    for row in rows:
        if row.connector_id not in by_connector:
            by_connector[row.connector_id] = row
    items = []
    for connector_id in sorted(by_connector.keys()):
        row = by_connector[connector_id]
        items.append(
            {
                "connector_id": connector_id,
                "status": row.status,
                "error_code": row.error_code,
                "updated_at": row.event_at.isoformat(),
            }
        )
    return items


def _active_transaction_for_cp(db: Session, charge_point_id: str) -> Transaction | None:
    return db.execute(
        select(Transaction)
        .where(Transaction.charge_point_id == charge_point_id, Transaction.status == TransactionStatus.ACTIVE)
        .order_by(desc(Transaction.started_at))
        .limit(1)
    ).scalars().first()


def _enum_from_value(enum_cls: Any, raw: str, field: str) -> Any:
    for member in enum_cls:
        if str(member.value).lower() == raw.lower() or str(member.name).lower() == raw.lower():
            return member
    allowed = ", ".join([str(item.value) for item in enum_cls])
    raise HTTPException(status_code=422, detail=f"invalid {field}. allowed: {allowed}")


def _extract_payload_value(payload: dict[str, Any], *keys: str) -> Any:
    for key in keys:
        if key in payload:
            return payload[key]
    return None


def _normalize_command_name(command: str) -> str:
    normalized = command.strip()
    if normalized == "Remote Start Transaction":
        normalized = "RemoteStartTransaction"
    if normalized == "Remote Stop Transaction":
        normalized = "RemoteStopTransaction"
    if normalized == "Change Availability":
        normalized = "ChangeAvailability"
    if normalized == "Trigger Message":
        normalized = "TriggerMessage"
    if normalized == "Unlock Connector":
        normalized = "UnlockConnector"
    if normalized == "Clear Cache":
        normalized = "ClearCache"
    if normalized == "Change Configuration":
        normalized = "ChangeConfiguration"
    if normalized == "Get Configuration":
        normalized = "GetConfiguration"
    if normalized == "Get Composite Schedule":
        normalized = "GetCompositeSchedule"
    if normalized == "Set Charging Profile":
        normalized = "SetChargingProfile"
    if normalized == "Clear Charging Profile":
        normalized = "ClearChargingProfile"
    return normalized


SUPPORTED_COMMANDS = {
    "RemoteStartTransaction",
    "RemoteStopTransaction",
    "ChangeAvailability",
    "Reset",
    "TriggerMessage",
    "UnlockConnector",
    "ClearCache",
    "ChangeConfiguration",
    "GetConfiguration",
    "GetCompositeSchedule",
    "SetChargingProfile",
    "ClearChargingProfile",
}


def _validate_command_payload(
    db: Session,
    charge_point_id: str,
    command: str,
    payload: dict[str, Any],
) -> tuple[str, dict[str, Any]]:
    normalized = _normalize_command_name(command)
    if normalized not in SUPPORTED_COMMANDS:
        supported = ", ".join(sorted(SUPPORTED_COMMANDS))
        raise HTTPException(status_code=422, detail=f"command unsupported: {normalized}. supported: {supported}")

    prepared = dict(payload)
    if normalized == "RemoteStartTransaction":
        id_tag = _extract_payload_value(prepared, "idTag", "id_tag")
        if id_tag is None or not str(id_tag).strip():
            raise HTTPException(status_code=422, detail="RemoteStartTransaction requires idTag (or id_tag).")
    elif normalized == "RemoteStopTransaction":
        tx_id = _extract_payload_value(prepared, "transactionId", "transaction_id")
        if tx_id is None:
            active_tx = _active_transaction_for_cp(db, charge_point_id)
            if active_tx is None:
                raise HTTPException(
                    status_code=422,
                    detail="RemoteStopTransaction requires transactionId, and no active transaction exists for this charge point.",
                )
            prepared["transaction_id"] = active_tx.ocpp_transaction_id
        else:
            try:
                int(tx_id)
            except Exception:
                raise HTTPException(status_code=422, detail="transactionId must be an integer.") from None
    elif normalized == "ChangeAvailability":
        requested_type = _extract_payload_value(prepared, "type", "availability")
        if requested_type is None:
            raise HTTPException(status_code=422, detail="ChangeAvailability requires type (or availability).")
    elif normalized == "Reset":
        if _extract_payload_value(prepared, "type") is None:
            raise HTTPException(status_code=422, detail="Reset requires type.")
    elif normalized == "TriggerMessage":
        if _extract_payload_value(prepared, "requestedMessage", "requested_message") is None:
            raise HTTPException(status_code=422, detail="TriggerMessage requires requestedMessage (or requested_message).")

    return normalized, prepared


def _command_payload_summary(command: str, payload: dict[str, Any]) -> str:
    normalized = _normalize_command_name(command)
    if normalized == "RemoteStopTransaction":
        tx_id = _extract_payload_value(payload, "transactionId", "transaction_id")
        return f"tx={tx_id}" if tx_id is not None else "tx=<auto>"
    if normalized == "RemoteStartTransaction":
        id_tag = _extract_payload_value(payload, "idTag", "id_tag")
        connector = _extract_payload_value(payload, "connectorId", "connector_id")
        if connector is not None:
            return f"idTag={id_tag}, connector={connector}"
        return f"idTag={id_tag}"
    if normalized == "TriggerMessage":
        requested = _extract_payload_value(payload, "requestedMessage", "requested_message")
        return f"requested={requested}"
    keys = sorted(list(payload.keys()))
    if not keys:
        return "{}"
    preview = ", ".join(keys[:3])
    if len(keys) > 3:
        preview += f" +{len(keys) - 3}"
    return preview


def _command_history_row(item: dict[str, Any]) -> dict[str, Any]:
    command = _normalize_command_name(str(item.get("command") or ""))
    raw_payload = item.get("request_payload")
    payload: dict[str, Any] = raw_payload if isinstance(raw_payload, dict) else {}
    status = str(item.get("status") or "pending")
    accepted = item.get("accepted")
    if accepted is None:
        accepted = status == "success"
    started_at = item.get("started_at") or item.get("timestamp")
    cp_id = item.get("charge_point_id")
    response = item.get("response")
    return {
        "id": item.get("id"),
        "cp_id": cp_id,
        "charge_point_id": cp_id,
        "command": command,
        "ok": bool(accepted),
        "payload_summary": _command_payload_summary(command, payload),
        "request_payload": payload,
        "started_at": started_at,
        "timestamp": started_at,
        "completed_at": item.get("completed_at"),
        "duration_ms": item.get("duration_ms"),
        "status": status,
        "accepted": bool(accepted),
        "result": response,
        "response": response,
        "error": item.get("error"),
    }


def _extract_response_status(command: str, response: dict[str, Any] | None) -> str | None:
    if not isinstance(response, dict):
        return None
    raw_status = response.get("status")
    if raw_status is None:
        return None
    value = getattr(raw_status, "value", raw_status)
    text = str(value).strip()
    return text or None


def _is_command_response_accepted(command: str, response: dict[str, Any] | None) -> tuple[bool, str | None]:
    status_text = _extract_response_status(command, response)
    if status_text is None:
        # Some command responses have no status field (for example GetConfiguration).
        return True, None

    normalized = _normalize_command_name(command)
    key = status_text.strip().lower().replace("_", "")
    accepted_statuses: dict[str, set[str]] = {
        "RemoteStartTransaction": {"accepted"},
        "RemoteStopTransaction": {"accepted"},
        "ChangeAvailability": {"accepted", "scheduled"},
        "Reset": {"accepted"},
        "TriggerMessage": {"accepted"},
        "UnlockConnector": {"unlocked"},
        "ClearCache": {"accepted"},
        "ChangeConfiguration": {"accepted", "rebootrequired"},
        "GetCompositeSchedule": {"accepted"},
        "SetChargingProfile": {"accepted"},
        "ClearChargingProfile": {"accepted"},
    }

    if normalized == "GetConfiguration":
        return True, status_text

    allowed = accepted_statuses.get(normalized)
    if allowed is None:
        # Fall back to common negative states for unknown command types.
        if key in {"rejected", "failed", "notimplemented", "notsupported", "unlockfailed", "unknown"}:
            return False, status_text
        return True, status_text

    return key in allowed, status_text


def _build_command_request(command: str, payload: dict[str, Any]) -> Any:
    normalized = _normalize_command_name(command)

    if normalized == "RemoteStartTransaction":
        id_tag = str(payload.get("id_tag") or payload.get("idTag") or "DEMO-TAG-001")
        connector_id = payload.get("connector_id")
        return ocpp_call.RemoteStartTransaction(id_tag=id_tag, connector_id=int(connector_id) if connector_id else None)
    if normalized == "RemoteStopTransaction":
        tx_id = payload.get("transaction_id") or payload.get("transactionId")
        if tx_id is None:
            raise HTTPException(status_code=422, detail="transaction_id is required")
        return ocpp_call.RemoteStopTransaction(transaction_id=int(tx_id))
    if normalized == "ChangeAvailability":
        connector_id = int(payload.get("connector_id", 1))
        availability = _enum_from_value(
            ocpp_enums.AvailabilityType, str(payload.get("type") or payload.get("availability") or "Operative"), "type"
        )
        return ocpp_call.ChangeAvailability(connector_id=connector_id, type=availability)
    if normalized == "Reset":
        reset_type = _enum_from_value(ocpp_enums.ResetType, str(payload.get("type") or "Soft"), "type")
        return ocpp_call.Reset(type=reset_type)
    if normalized == "TriggerMessage":
        requested_message = _enum_from_value(
            ocpp_enums.MessageTrigger,
            str(payload.get("requested_message") or payload.get("requestedMessage") or "Heartbeat"),
            "requested_message",
        )
        connector_id = payload.get("connector_id")
        return ocpp_call.TriggerMessage(
            requested_message=requested_message,
            connector_id=int(connector_id) if connector_id else None,
        )
    if normalized == "UnlockConnector":
        connector_id = int(payload.get("connector_id", 1))
        return ocpp_call.UnlockConnector(connector_id=connector_id)
    if normalized == "ClearCache":
        return ocpp_call.ClearCache()
    if normalized == "ChangeConfiguration":
        key = str(payload.get("key") or "").strip()
        value = str(payload.get("value") or "").strip()
        if not key:
            raise HTTPException(status_code=422, detail="key is required")
        return ocpp_call.ChangeConfiguration(key=key, value=value)
    if normalized == "GetConfiguration":
        config_key = payload.get("key")
        config_keys = [str(config_key)] if config_key else None
        return ocpp_call.GetConfiguration(key=config_keys)
    if normalized == "GetCompositeSchedule":
        connector_id = int(payload.get("connector_id", 1))
        duration = int(payload.get("duration", 300))
        unit_value = payload.get("charging_rate_unit")
        unit = _enum_from_value(ocpp_enums.ChargingRateUnitType, str(unit_value), "charging_rate_unit") if unit_value else None
        return ocpp_call.GetCompositeSchedule(connector_id=connector_id, duration=duration, charging_rate_unit=unit)
    if normalized == "SetChargingProfile":
        connector_id = int(payload.get("connector_id", 1))
        profile = payload.get("cs_charging_profiles")
        if not isinstance(profile, dict):
            profile = {
                "chargingProfileId": int(payload.get("charging_profile_id", 1)),
                "stackLevel": int(payload.get("stack_level", 0)),
                "chargingProfilePurpose": str(payload.get("charging_profile_purpose") or "TxDefaultProfile"),
                "chargingProfileKind": str(payload.get("charging_profile_kind") or "Absolute"),
                "chargingSchedule": {
                    "duration": int(payload.get("duration", 600)),
                    "chargingRateUnit": str(payload.get("charging_rate_unit", "W")),
                    "chargingSchedulePeriod": [
                        {"startPeriod": 0, "limit": float(payload.get("limit", 7000.0))}
                    ],
                },
            }
        return ocpp_call.SetChargingProfile(connector_id=connector_id, cs_charging_profiles=profile)
    if normalized == "ClearChargingProfile":
        profile_id = payload.get("id")
        connector_id = payload.get("connector_id")
        purpose_raw = payload.get("charging_profile_purpose")
        purpose = (
            _enum_from_value(ocpp_enums.ChargingProfilePurposeType, str(purpose_raw), "charging_profile_purpose")
            if purpose_raw
            else None
        )
        stack_level = payload.get("stack_level")
        return ocpp_call.ClearChargingProfile(
            id=int(profile_id) if profile_id is not None else None,
            connector_id=int(connector_id) if connector_id is not None else None,
            charging_profile_purpose=purpose,
            stack_level=int(stack_level) if stack_level is not None else None,
        )
    raise HTTPException(status_code=400, detail=f"unsupported command: {command}")


async def _execute_command(
    *,
    request: Request,
    db: Session,
    charge_point_id: str,
    command: str,
    payload: dict[str, Any],
) -> dict[str, Any]:
    if not charge_point_id:
        raise HTTPException(status_code=422, detail="cp_id is required")

    active: dict[str, Any] = request.app.state.active_connections
    store = _observability(request)
    runtime_rows = store.get_runtime()
    if not isinstance(runtime_rows, list):
        runtime_rows = []
    runtime_known = any(
        str(item.get("charge_point_id") or "") == charge_point_id
        for item in runtime_rows
    )
    known_cp = db.get(ChargePoint, charge_point_id)
    if known_cp is None and charge_point_id not in active and not runtime_known:
        raise HTTPException(status_code=404, detail=f"unknown charge point: {charge_point_id}")

    handler = active.get(charge_point_id)
    if handler is None:
        raise HTTPException(status_code=409, detail=f"charge point offline: {charge_point_id}")

    normalized_command, prepared_payload = _validate_command_payload(db, charge_point_id, command, payload)
    command_request = _build_command_request(normalized_command, prepared_payload)

    command_id = store.record_command_start(charge_point_id, normalized_command, prepared_payload)
    started = time.perf_counter()
    try:
        result = await asyncio.wait_for(handler.call(command_request), timeout=20.0)
        duration_ms = int((time.perf_counter() - started) * 1000)
        response = _to_jsonable(result)
        accepted_by_cp, response_status = _is_command_response_accepted(normalized_command, response if isinstance(response, dict) else None)
        error_message: str | None = None
        if not accepted_by_cp:
            error_message = f"Charge point rejected command: {normalized_command} (status={response_status or 'Rejected'})."
            if normalized_command == "RemoteStopTransaction":
                error_message = (
                    f"{error_message} This usually means there is no active transaction for the provided transactionId."
                )
        store.record_command_result(
            command_id,
            success=accepted_by_cp,
            duration_ms=duration_ms,
            response=response,
            error=error_message,
        )
        store.add_event(
            "command.success" if accepted_by_cp else "command.rejected",
            charge_point_id,
            "info" if accepted_by_cp else "warning",
            {
                "command": normalized_command,
                "duration_ms": duration_ms,
                "response_status": response_status,
                "accepted": accepted_by_cp,
            },
        )
        return {
            "ok": accepted_by_cp,
            "command_id": command_id,
            "cp_id": charge_point_id,
            "command": normalized_command,
            "accepted": accepted_by_cp,
            "status": "success" if accepted_by_cp else "failed",
            "duration_ms": duration_ms,
            "response": response,
            "error": error_message,
        }
    except asyncio.TimeoutError:
        duration_ms = int((time.perf_counter() - started) * 1000)
        message = "command timed out"
        store.record_command_result(command_id, success=False, duration_ms=duration_ms, error=message, timeout=True)
        store.add_event("command.timeout", charge_point_id, "warning", {"command": normalized_command, "duration_ms": duration_ms})
        return {
            "ok": False,
            "command_id": command_id,
            "cp_id": charge_point_id,
            "command": normalized_command,
            "accepted": False,
            "status": "failed",
            "duration_ms": duration_ms,
            "response": None,
            "error": message,
        }
    except HTTPException:
        raise
    except Exception as exc:
        duration_ms = int((time.perf_counter() - started) * 1000)
        message = f"{type(exc).__name__}: {exc}"
        store.record_command_result(command_id, success=False, duration_ms=duration_ms, error=message)
        store.add_event(
            "command.failed",
            charge_point_id,
            "error",
            {"command": normalized_command, "duration_ms": duration_ms, "error": message},
        )
        return {
            "ok": False,
            "command_id": command_id,
            "cp_id": charge_point_id,
            "command": normalized_command,
            "accepted": False,
            "status": "failed",
            "duration_ms": duration_ms,
            "response": None,
            "error": message,
        }


def _latest_connector_statuses_by_cp(db: Session) -> dict[str, list[dict[str, Any]]]:
    rows = db.execute(select(ConnectorStatusEvent).order_by(desc(ConnectorStatusEvent.event_at))).scalars().all()
    by_cp: dict[str, dict[int, ConnectorStatusEvent]] = {}
    for row in rows:
        cp_map = by_cp.setdefault(row.charge_point_id, {})
        if row.connector_id not in cp_map:
            cp_map[row.connector_id] = row
    payload: dict[str, list[dict[str, Any]]] = {}
    for cp_id, connector_map in by_cp.items():
        payload[cp_id] = [
            {
                "connector_id": connector_id,
                "status": connector_map[connector_id].status,
                "error_code": connector_map[connector_id].error_code,
                "updated_at": connector_map[connector_id].event_at.isoformat(),
            }
            for connector_id in sorted(connector_map.keys())
        ]
    return payload


def _admin_charge_points_snapshot(request: Request, db: Session) -> list[dict[str, Any]]:
    store = _observability(request)
    cps = db.execute(select(ChargePoint).order_by(desc(ChargePoint.last_seen_at))).scalars().all()
    active_connections = set(getattr(request.app.state, "active_connections", {}).keys())
    active_tx_rows = db.execute(
        select(Transaction.charge_point_id, Transaction.ocpp_transaction_id).where(Transaction.status == TransactionStatus.ACTIVE)
    ).all()
    active_tx_map = {row[0]: row[1] for row in active_tx_rows}
    connector_map = _latest_connector_statuses_by_cp(db)

    known_ids = {cp.id for cp in cps}
    items: list[dict[str, Any]] = []

    for cp in cps:
        runtime = store.get_runtime(cp.id)
        assert isinstance(runtime, dict)
        websocket_connected = bool(runtime.get("transport_connected")) or cp.id in active_connections
        registration_status = _registration_state(runtime.get("registration_status"))
        last_seen_at = runtime.get("last_message_at") or cp.last_seen_at.isoformat()
        health = _build_health_snapshot(store, cp.id, runtime, websocket_connected, last_seen_at)
        items.append(
            {
                "cp_id": cp.id,
                "online": websocket_connected,
                "connection_status": cp.connection_status.value,
                "registration_status": registration_status,
                "vendor": cp.vendor,
                "model": cp.model,
                "firmware": cp.firmware_version,
                "websocket_connected": websocket_connected,
                "websocket_health": runtime.get("ws_health", "unknown"),
                "last_seen_at": last_seen_at,
                "last_message_at": runtime.get("last_message_at"),
                "active_transaction_id": active_tx_map.get(cp.id),
                "connector_statuses": connector_map.get(cp.id, []),
                "health": health,
            }
        )

    for cp_id in sorted(active_connections - known_ids):
        runtime = store.get_runtime(cp_id)
        assert isinstance(runtime, dict)
        websocket_connected = True
        registration_status = _registration_state(runtime.get("registration_status"))
        last_seen_at = runtime.get("last_message_at") or runtime.get("last_protocol_exchange_at")
        health = _build_health_snapshot(store, cp_id, runtime, websocket_connected, last_seen_at)
        items.append(
            {
                "cp_id": cp_id,
                "online": True,
                "connection_status": ChargePointConnectionStatus.ONLINE.value,
                "registration_status": registration_status,
                "vendor": None,
                "model": None,
                "firmware": None,
                "websocket_connected": True,
                "websocket_health": runtime.get("ws_health", "healthy"),
                "last_seen_at": last_seen_at,
                "last_message_at": runtime.get("last_message_at"),
                "active_transaction_id": active_tx_map.get(cp_id),
                "connector_statuses": connector_map.get(cp_id, []),
                "health": health,
            }
        )

    items.sort(key=lambda item: (not bool(item["online"]), item["cp_id"]))
    return items


@router.get("/control-plane", response_class=HTMLResponse)
def control_plane(request: Request) -> HTMLResponse:
    return templates.TemplateResponse(
        request=request,
        name="control_plane.html",
        context={
            "title": "OCPP 1.6J Control Plane",
            "selected_cp_id": "",
            "default_config": DEFAULT_CONFIG,
        },
    )


@router.get("/control-plane/charge-points/{charge_point_id}", response_class=HTMLResponse)
def control_plane_cp(request: Request, charge_point_id: str) -> HTMLResponse:
    return templates.TemplateResponse(
        request=request,
        name="control_plane.html",
        context={
            "title": f"OCPP 1.6J Control Plane - {charge_point_id}",
            "selected_cp_id": charge_point_id,
            "default_config": DEFAULT_CONFIG,
        },
    )


@router.get("/api/control/fleet/summary")
def control_fleet_summary(request: Request, db: Session = Depends(get_db_session)) -> dict[str, Any]:
    store = _observability(request)
    online_count = db.scalar(
        select(func.count(ChargePoint.id)).where(ChargePoint.connection_status == ChargePointConnectionStatus.ONLINE)
    ) or 0
    total_count = db.scalar(select(func.count(ChargePoint.id))) or 0
    active_sessions = db.scalar(
        select(func.count(Transaction.id)).where(Transaction.status == TransactionStatus.ACTIVE)
    ) or 0
    runtime_rows = store.get_runtime()
    reconnect_count = sum(int(item.get("reconnect_count", 0)) for item in runtime_rows) if isinstance(runtime_rows, list) else 0
    command_success = sum(int(item.get("command_success_count", 0)) for item in runtime_rows) if isinstance(runtime_rows, list) else 0
    command_failure = sum(int(item.get("command_failure_count", 0)) for item in runtime_rows) if isinstance(runtime_rows, list) else 0
    timeouts = sum(int(item.get("command_timeout_count", 0)) for item in runtime_rows) if isinstance(runtime_rows, list) else 0
    success_rate = (
        round((command_success / max(1, command_success + command_failure)) * 100.0, 1)
        if (command_success + command_failure) > 0
        else None
    )
    stale_count: int = 0
    for runtime in runtime_rows if isinstance(runtime_rows, list) else []:
        cp_id = str(runtime.get("charge_point_id") or "")
        if not cp_id:
            continue
        metrics = _heartbeat_metrics(store, cp_id, runtime)
        age = metrics.get("heartbeat_age_seconds")
        expected = metrics.get("expected_interval_seconds")
        if age is not None and expected and age > expected * 3:
            stale_count += 1

    now = utcnow()
    buckets: list[dict[str, Any]] = []
    for step in range(11, -1, -1):
        start = now - timedelta(minutes=(step + 1) * 5)
        end = now - timedelta(minutes=step * 5)
        sessions = db.scalar(
            select(func.count(Transaction.id)).where(Transaction.started_at >= start, Transaction.started_at < end)
        ) or 0
        meter_total = db.scalar(
            select(func.coalesce(func.sum(MeterValue.value), 0.0)).where(
                MeterValue.measured_at >= start,
                MeterValue.measured_at < end,
            )
        ) or 0.0
        buckets.append(
            {
                "bucket_start": start.isoformat(),
                "sessions": int(sessions),
                "meter_flow": float(meter_total),
            }
        )

    return {
        "generated_at": to_ocpp_datetime(),
        "kpis": {
            "connected_charge_points": int(online_count),
            "total_charge_points": int(total_count),
            "active_websocket_links": int(len(request.app.state.active_connections)),
            "active_transactions": int(active_sessions),
            "command_success_rate": success_rate,
            "reconnect_count": int(reconnect_count),
            "stale_heartbeat_count": int(stale_count),
            "command_timeout_count": int(timeouts),
        },
        "trend": buckets,
    }


@router.get("/api/control/fleet/charge-points")
def control_fleet_charge_points(
    request: Request,
    db: Session = Depends(get_db_session),
    status: str | None = Query(default=None),
    search: str | None = Query(default=None),
    vendor: str | None = Query(default=None),
    model: str | None = Query(default=None),
) -> dict[str, Any]:
    store = _observability(request)
    cps = db.execute(select(ChargePoint).order_by(desc(ChargePoint.last_seen_at))).scalars().all()
    active_tx_rows = db.execute(
        select(Transaction.charge_point_id, Transaction.ocpp_transaction_id).where(Transaction.status == TransactionStatus.ACTIVE)
    ).all()
    active_tx_map = {row[0]: row[1] for row in active_tx_rows}
    latest_meter_rows = db.execute(
        select(MeterValue.charge_point_id, func.max(MeterValue.measured_at)).group_by(MeterValue.charge_point_id)
    ).all()
    latest_meter_map = {row[0]: row[1] for row in latest_meter_rows}

    latest_status_by_cp: dict[str, ConnectorStatusEvent] = {}
    for event in db.execute(select(ConnectorStatusEvent).order_by(desc(ConnectorStatusEvent.event_at))).scalars().all():
        if event.charge_point_id not in latest_status_by_cp:
            latest_status_by_cp[event.charge_point_id] = event

    rows: list[dict[str, Any]] = []
    for cp in cps:
        runtime = store.get_runtime(cp.id)
        assert isinstance(runtime, dict)
        heartbeat = _heartbeat_metrics(store, cp.id, runtime)
        latest_status = latest_status_by_cp.get(cp.id)
        current_status = latest_status.status if latest_status is not None else "Unknown"
        fault_state = latest_status.error_code if latest_status is not None else None
        if fault_state and str(fault_state).lower() == "noerror":
            fault_state = "NoError"
        meter_ts = latest_meter_map.get(cp.id)
        rows.append(
            {
                "id": cp.id,
                "vendor": cp.vendor,
                "model": cp.model,
                "firmware": cp.firmware_version,
                "registration_status": runtime.get("registration_status", "pending"),
                "current_charger_status": current_status,
                "active_transaction_id": active_tx_map.get(cp.id),
                "last_heartbeat": heartbeat.get("last_heartbeat_at"),
                "heartbeat_age_seconds": heartbeat.get("heartbeat_age_seconds"),
                "heartbeat_state": heartbeat.get("state"),
                "expected_heartbeat_interval_seconds": heartbeat.get("expected_interval_seconds"),
                "websocket_health": runtime.get("ws_health", "unknown"),
                "last_meter_value_timestamp": meter_ts.isoformat() if meter_ts else None,
                "fault_state": fault_state,
                "connection_status": cp.connection_status.value,
                "transport_connected": runtime.get("transport_connected", False),
                "last_seen_at": cp.last_seen_at.isoformat(),
            }
        )

    filtered: list[dict[str, Any]] = []
    for row in rows:
        if status and status.lower() not in {str(row["connection_status"]).lower(), str(row["current_charger_status"]).lower()}:
            continue
        if search and search.lower() not in str(row["id"]).lower():
            continue
        if vendor and str(row.get("vendor") or "").lower() != vendor.lower():
            continue
        if model and str(row.get("model") or "").lower() != model.lower():
            continue
        filtered.append(row)

    return {"items": filtered, "total": len(filtered)}


@router.get("/api/control/charge-points/options")
def control_charge_point_options(request: Request, db: Session = Depends(get_db_session)) -> dict[str, Any]:
    snapshots = _admin_charge_points_snapshot(request, db)
    items = [
        {
            "id": item["cp_id"],
            "vendor": item["vendor"],
            "model": item["model"],
            "connected": bool(item["online"]),
            "connection_status": item["connection_status"],
            "ws_health": item["websocket_health"],
            "heartbeat_state": item.get("health", {}).get("overall_health_status", "warning"),
            "last_seen_at": item["last_seen_at"],
            "last_heartbeat_at": item.get("health", {}).get("last_heartbeat_at"),
            "active_transaction_id": item.get("active_transaction_id"),
            "registration_status": item.get("registration_status"),
        }
        for item in snapshots
    ]
    connected_count = sum(1 for item in items if item["connected"])
    return {"items": items, "connected_count": connected_count, "total": len(items)}


@router.get("/api/admin/charge-points")
def admin_charge_points(request: Request, db: Session = Depends(get_db_session)) -> dict[str, Any]:
    items = _admin_charge_points_snapshot(request, db)
    return {
        "items": items,
        "total": len(items),
        "connected_count": sum(1 for item in items if item["online"]),
    }


@router.get("/api/admin/charge-points/{charge_point_id}")
def admin_charge_point_detail(charge_point_id: str, request: Request, db: Session = Depends(get_db_session)) -> dict[str, Any]:
    items = _admin_charge_points_snapshot(request, db)
    selected = next((item for item in items if item["cp_id"] == charge_point_id), None)
    if selected is None:
        raise HTTPException(status_code=404, detail=f"unknown charge point: {charge_point_id}")

    store = _observability(request)
    commands = [
        _command_history_row(item)
        for item in store.list_commands(limit=300)
        if item.get("charge_point_id") == charge_point_id
    ][:30]
    selected["recent_commands"] = commands
    return selected


@router.get("/api/admin/charge-points/{charge_point_id}/health")
def admin_charge_point_health(charge_point_id: str, request: Request, db: Session = Depends(get_db_session)) -> dict[str, Any]:
    items = _admin_charge_points_snapshot(request, db)
    selected = next((item for item in items if item["cp_id"] == charge_point_id), None)
    if selected is None:
        raise HTTPException(status_code=404, detail=f"unknown charge point: {charge_point_id}")
    return selected["health"]


@router.get("/api/admin/charge-points/{charge_point_id}/heartbeat")
def admin_charge_point_heartbeat(charge_point_id: str, request: Request, db: Session = Depends(get_db_session)) -> dict[str, Any]:
    items = _admin_charge_points_snapshot(request, db)
    selected = next((item for item in items if item["cp_id"] == charge_point_id), None)
    if selected is None:
        raise HTTPException(status_code=404, detail=f"unknown charge point: {charge_point_id}")
    health = selected["health"]
    heartbeat = health.get("heartbeat", {})
    return {
        "cp_id": charge_point_id,
        "overall_health_status": health.get("overall_health_status"),
        "websocket_connected": health.get("websocket_connected"),
        "last_heartbeat_req_at": health.get("last_heartbeat_req_at"),
        "last_heartbeat_conf_at": health.get("last_heartbeat_conf_at"),
        "last_heartbeat_at": health.get("last_heartbeat_at"),
        "expected_heartbeat_interval_seconds": health.get("expected_heartbeat_interval_seconds"),
        "expected_heartbeat_interval_source": health.get("expected_heartbeat_interval_source"),
        "expected_heartbeat_interval_confidence": health.get("expected_heartbeat_interval_confidence"),
        "heartbeat_age_seconds": health.get("heartbeat_age_seconds"),
        "heartbeat_delay_ratio": health.get("heartbeat_delay_ratio"),
        "missed_heartbeat_count": health.get("missed_heartbeat_count"),
        "average_heartbeat_delay_seconds": health.get("average_heartbeat_delay_seconds"),
        "latest_heartbeat_delay_seconds": health.get("latest_heartbeat_delay_seconds"),
        "interval_timeline": heartbeat.get("heartbeat_interval_timeline", []),
    }


@router.get("/api/control/charge-points/{charge_point_id}")
def control_charge_point_detail(charge_point_id: str, request: Request, db: Session = Depends(get_db_session)) -> dict[str, Any]:
    store = _observability(request)
    cp = db.get(ChargePoint, charge_point_id)
    if cp is None:
        raise HTTPException(status_code=404, detail="charge point not found")
    runtime = store.get_runtime(charge_point_id)
    assert isinstance(runtime, dict)
    heartbeat = _heartbeat_metrics(store, charge_point_id, runtime)

    latest_status = db.execute(
        select(ConnectorStatusEvent)
        .where(ConnectorStatusEvent.charge_point_id == charge_point_id)
        .order_by(desc(ConnectorStatusEvent.event_at))
        .limit(1)
    ).scalars().first()
    active_tx = db.execute(
        select(Transaction)
        .where(Transaction.charge_point_id == charge_point_id, Transaction.status == TransactionStatus.ACTIVE)
        .order_by(desc(Transaction.started_at))
        .limit(1)
    ).scalars().first()

    raw_commands: list[dict[str, Any]] = [
        item
        for item in store.list_commands(limit=200)
        if item.get("charge_point_id") == charge_point_id
    ]
    commands = raw_commands[:20]
    summary = {
        "id": cp.id,
        "vendor": cp.vendor,
        "model": cp.model,
        "firmware": cp.firmware_version,
        "connection_status": cp.connection_status.value,
        "registration_status": runtime.get("registration_status", "pending"),
        "current_status": latest_status.status if latest_status is not None else "Unknown",
        "error_code": latest_status.error_code if latest_status is not None else None,
        "active_transaction_id": active_tx.ocpp_transaction_id if active_tx else None,
        "last_seen_at": cp.last_seen_at.isoformat(),
        "last_heartbeat_at": heartbeat.get("last_heartbeat_at"),
        "heartbeat_age_seconds": heartbeat.get("heartbeat_age_seconds"),
        "heartbeat_state": heartbeat.get("state"),
        "expected_heartbeat_interval_seconds": heartbeat.get("expected_interval_seconds"),
        "ws_connected": bool(runtime.get("transport_connected")),
        "ws_health": runtime.get("ws_health"),
        "ws_latency_ms": runtime.get("ws_latency_ms"),
        "reconnect_count": runtime.get("reconnect_count", 0),
        "disconnect_count": runtime.get("disconnect_count", 0),
        "last_meter_value_at": runtime.get("last_meter_value_at"),
        "command_summary": {
            "success": runtime.get("command_success_count", 0),
            "failed": runtime.get("command_failure_count", 0),
            "timeouts": runtime.get("command_timeout_count", 0),
        },
        "recent_commands": commands,
    }
    return summary


@router.get("/api/control/charge-points/{charge_point_id}/telemetry")
def control_charge_point_telemetry(
    charge_point_id: str,
    request: Request,
    db: Session = Depends(get_db_session),
    range_key: str = Query(default="15m", alias="range"),
    connector_id: int | None = Query(default=None),
    measurand: str | None = Query(default=None),
) -> dict[str, Any]:
    store = _observability(request)
    start_at = utcnow() - _range_to_delta(range_key)
    query = select(MeterValue).where(
        MeterValue.charge_point_id == charge_point_id,
        MeterValue.measured_at >= start_at,
    )
    if connector_id is not None:
        query = query.where(MeterValue.connector_id == connector_id)
    if measurand:
        query = query.where(MeterValue.measurand == measurand)
    meter_rows = db.execute(query.order_by(MeterValue.measured_at)).scalars().all()

    series_map: dict[str, list[dict[str, Any]]] = {}
    for row in meter_rows:
        key = row.measurand or "Energy.Active.Import.Register"
        series_map.setdefault(key, []).append({"t": row.measured_at.isoformat(), "v": float(row.value)})

    meter_rate: dict[str, int] = {}
    for row in meter_rows:
        bucket = row.measured_at.replace(second=0, microsecond=0).isoformat()
        meter_rate[bucket] = meter_rate.get(bucket, 0) + 1
    meter_rate_series = [{"t": key, "v": meter_rate[key]} for key in sorted(meter_rate.keys())]

    status_rows = db.execute(
        select(ConnectorStatusEvent)
        .where(ConnectorStatusEvent.charge_point_id == charge_point_id, ConnectorStatusEvent.event_at >= start_at)
        .order_by(ConnectorStatusEvent.event_at)
    ).scalars().all()
    status_timeline = [
        {
            "t": row.event_at.isoformat(),
            "status": row.status,
            "error_code": row.error_code,
            "connector_id": row.connector_id,
        }
        for row in status_rows
    ]

    tx_rows = db.execute(
        select(Transaction)
        .where(Transaction.charge_point_id == charge_point_id)
        .order_by(desc(Transaction.started_at))
        .limit(100)
    ).scalars().all()
    transaction_timeline = [
        {
            "transaction_id": row.ocpp_transaction_id,
            "started_at": row.started_at.isoformat(),
            "ended_at": row.ended_at.isoformat() if row.ended_at else None,
            "status": row.status.value,
        }
        for row in tx_rows
        if row.started_at >= start_at or (row.ended_at and row.ended_at >= start_at)
    ]

    heartbeats = [
        msg
        for msg in store.list_messages(limit=3000)
        if msg.get("charge_point_id") == charge_point_id and msg.get("action") == "Heartbeat"
    ]
    heartbeat_series = [
        {"t": msg["timestamp"], "direction": msg["direction"]}
        for msg in reversed(heartbeats)
        if _parse_iso(msg["timestamp"]) and _parse_iso(msg["timestamp"]) >= start_at
    ]

    return {
        "range": range_key,
        "from": start_at.isoformat(),
        "to": utcnow().isoformat(),
        "series": [{"name": key, "points": points} for key, points in series_map.items()],
        "meter_arrival_rate": meter_rate_series,
        "status_timeline": status_timeline,
        "transaction_timeline": transaction_timeline,
        "heartbeat_timeline": heartbeat_series,
        "ws_latency_timeline": [],
    }


@router.get("/api/control/charge-points/{charge_point_id}/health")
def control_charge_point_health(charge_point_id: str, request: Request) -> dict[str, Any]:
    store = _observability(request)
    runtime = store.get_runtime(charge_point_id)
    assert isinstance(runtime, dict)
    heartbeat = _heartbeat_metrics(store, charge_point_id, runtime)
    websocket_connected = bool(runtime.get("transport_connected"))
    health = _build_health_snapshot(store, charge_point_id, runtime, websocket_connected, runtime.get("last_message_at"))
    ws_latency = runtime.get("ws_latency_ms")
    protocol_state = heartbeat.get("state")
    return {
        "cp_id": charge_point_id,
        "overall_health_status": health.get("overall_health_status"),
        "transport_state": health.get("transport_state"),
        "protocol_state": health.get("protocol_state"),
        "heartbeat": heartbeat,
        "transport": {
            "websocket_connected": websocket_connected,
            "websocket_ping_latency_ms": ws_latency,
            "reconnect_count": int(runtime.get("reconnect_count", 0)),
            "disconnect_count": int(runtime.get("disconnect_count", 0)),
            "connection_quality": runtime.get("ws_health", "unknown"),
        },
        "protocol": {
            "state": protocol_state,
            "last_heartbeat_req_at": heartbeat.get("last_heartbeat_req_at"),
            "last_heartbeat_conf_at": heartbeat.get("last_heartbeat_conf_at"),
            "heartbeat_age_seconds": heartbeat.get("heartbeat_age_seconds"),
            "expected_heartbeat_interval_seconds": heartbeat.get("expected_interval_seconds"),
            "missed_heartbeat_count": heartbeat.get("missed_heartbeat_count"),
            "average_heartbeat_delay_seconds": heartbeat.get("average_heartbeat_delay_seconds"),
            "latest_heartbeat_delay_seconds": heartbeat.get("latest_heartbeat_delay_seconds"),
            "stale_heartbeat": protocol_state == "stale",
            "heartbeat_delay_ratio": heartbeat.get("heartbeat_delay_ratio"),
            "boot_registration_status": runtime.get("registration_status", "pending"),
            "last_successful_ocpp_response_at": runtime.get("last_successful_response_at"),
            "last_protocol_exchange_at": runtime.get("last_protocol_exchange_at"),
            "last_protocol_activity_seconds": health.get("last_protocol_activity_seconds"),
            "command_timeout_count": int(runtime.get("command_timeout_count", 0)),
            "protocol_error_count": int(runtime.get("protocol_error_count", 0)),
            "message_failure_count": int(runtime.get("message_failure_count", 0)),
        },
    }


@router.get("/api/control/charge-points/{charge_point_id}/transactions")
def control_charge_point_transactions(charge_point_id: str, db: Session = Depends(get_db_session)) -> dict[str, Any]:
    rows = db.execute(
        select(Transaction)
        .where(Transaction.charge_point_id == charge_point_id)
        .order_by(desc(Transaction.started_at))
        .limit(300)
    ).scalars().all()
    payload = []
    for row in rows:
        duration_seconds = None
        if row.ended_at is not None:
            duration_seconds = int((row.ended_at - row.started_at).total_seconds())
        payload.append(
            {
                "id": row.id,
                "ocpp_transaction_id": row.ocpp_transaction_id,
                "charge_point_id": row.charge_point_id,
                "connector_id": row.connector_id,
                "id_tag": row.id_tag,
                "meter_start": row.meter_start,
                "meter_stop": row.meter_stop,
                "energy_delivered": (row.meter_stop - row.meter_start) if row.meter_stop is not None else None,
                "status": row.status.value,
                "started_at": row.started_at.isoformat(),
                "ended_at": row.ended_at.isoformat() if row.ended_at else None,
                "duration_seconds": duration_seconds,
                "stop_reason": row.stop_reason,
            }
        )
    return {"items": payload}


@router.get("/api/control/transactions/{transaction_id}")
def control_transaction_detail(transaction_id: int, db: Session = Depends(get_db_session)) -> dict[str, Any]:
    tx = db.get(Transaction, transaction_id)
    if tx is None:
        raise HTTPException(status_code=404, detail="transaction not found")
    meter_rows = db.execute(
        select(MeterValue)
        .where(MeterValue.transaction_id == transaction_id)
        .order_by(MeterValue.measured_at)
    ).scalars().all()
    return {
        "id": tx.id,
        "ocpp_transaction_id": tx.ocpp_transaction_id,
        "charge_point_id": tx.charge_point_id,
        "connector_id": tx.connector_id,
        "id_tag": tx.id_tag,
        "meter_start": tx.meter_start,
        "meter_stop": tx.meter_stop,
        "status": tx.status.value,
        "started_at": tx.started_at.isoformat(),
        "ended_at": tx.ended_at.isoformat() if tx.ended_at else None,
        "stop_reason": tx.stop_reason,
        "meter_values": [
            {
                "id": row.id,
                "measured_at": row.measured_at.isoformat(),
                "value": row.value,
                "measurand": row.measurand,
                "unit": row.unit,
            }
            for row in meter_rows
        ],
    }


@router.get("/api/control/messages")
def control_messages(
    request: Request,
    charge_point_id: str | None = Query(default=None),
    action: str | None = Query(default=None),
    direction: str | None = Query(default=None),
    q: str | None = Query(default=None),
    limit: int = Query(default=300, ge=1, le=2000),
) -> dict[str, Any]:
    store = _observability(request)
    rows = store.list_messages(limit=limit)
    filtered: list[dict[str, Any]] = []
    for row in rows:
        if charge_point_id and row.get("charge_point_id") != charge_point_id:
            continue
        if action and str(row.get("action") or "").lower() != action.lower():
            continue
        if direction and str(row.get("direction") or "").lower() != direction.lower():
            continue
        if q:
            haystack = json.dumps(row, ensure_ascii=False).lower()
            if q.lower() not in haystack:
                continue
        filtered.append(row)
    return {"items": filtered, "total": len(filtered)}


@router.get("/api/control/charge-points/{charge_point_id}/messages")
def control_messages_for_cp(
    charge_point_id: str,
    request: Request,
    limit: int = Query(default=300, ge=1, le=2000),
) -> dict[str, Any]:
    store = _observability(request)
    rows = [row for row in store.list_messages(limit=limit * 2) if row.get("charge_point_id") == charge_point_id]
    rows = rows[:limit]
    return {"items": rows, "total": len(rows)}


@router.get("/api/control/events")
def control_events(
    request: Request,
    charge_point_id: str | None = Query(default=None),
    severity: str | None = Query(default=None),
    limit: int = Query(default=300, ge=1, le=2000),
) -> dict[str, Any]:
    store = _observability(request)
    rows = store.list_events(limit=limit)
    filtered: list[dict[str, Any]] = []
    for row in rows:
        if charge_point_id and row.get("charge_point_id") != charge_point_id:
            continue
        if severity and str(row.get("severity") or "").lower() != severity.lower():
            continue
        filtered.append(row)
    return {"items": filtered, "total": len(filtered)}


@router.get("/api/control/commands/history")
def control_commands_history(
    request: Request,
    charge_point_id: str | None = Query(default=None),
    limit: int = Query(default=300, ge=1, le=2000),
) -> dict[str, Any]:
    store = _observability(request)
    rows = store.list_commands(limit=limit)
    if charge_point_id:
        rows = [row for row in rows if row.get("charge_point_id") == charge_point_id]
    return {"items": [_command_history_row(row) for row in rows], "total": len(rows)}


@router.get("/api/admin/commands/history")
def admin_commands_history(
    request: Request,
    cp_id: str | None = Query(default=None),
    limit: int = Query(default=300, ge=1, le=2000),
) -> dict[str, Any]:
    store = _observability(request)
    rows = store.list_commands(limit=limit)
    if cp_id:
        rows = [row for row in rows if row.get("charge_point_id") == cp_id]
    return {"items": [_command_history_row(row) for row in rows], "total": len(rows)}


@router.post("/api/control/charge-points/{charge_point_id}/commands")
async def control_send_command(
    charge_point_id: str,
    request: Request,
    db: Session = Depends(get_db_session),
) -> dict[str, Any]:
    body = await request.json()
    command = str(body.get("command") or "").strip()
    if not command:
        raise HTTPException(status_code=422, detail="command is required")
    payload = body.get("payload") if isinstance(body.get("payload"), dict) else {}
    if not isinstance(payload, dict):
        raise HTTPException(status_code=422, detail="payload must be an object")
    return await _execute_command(
        request=request,
        db=db,
        charge_point_id=charge_point_id,
        command=command,
        payload=payload,
    )


@router.post("/api/admin/commands/execute")
async def admin_execute_command(request: Request, db: Session = Depends(get_db_session)) -> dict[str, Any]:
    body = await request.json()
    charge_point_id = str(body.get("cp_id") or body.get("charge_point_id") or "").strip()
    if not charge_point_id:
        raise HTTPException(status_code=422, detail="cp_id is required")
    command = str(body.get("command") or "").strip()
    if not command:
        raise HTTPException(status_code=422, detail="command is required")
    payload = body.get("payload", {})
    if not isinstance(payload, dict):
        raise HTTPException(status_code=422, detail="payload must be an object")
    return await _execute_command(
        request=request,
        db=db,
        charge_point_id=charge_point_id,
        command=command,
        payload=payload,
    )


@router.get("/api/control/charge-points/{charge_point_id}/configuration")
def control_get_configuration(charge_point_id: str, request: Request) -> dict[str, Any]:
    store = _observability(request)
    return {"items": store.get_config(charge_point_id)}


@router.post("/api/control/charge-points/{charge_point_id}/configuration")
async def control_set_configuration(charge_point_id: str, request: Request) -> dict[str, Any]:
    body = await request.json()
    key = str(body.get("key") or "").strip()
    value = str(body.get("value") or "").strip()
    if not key:
        raise HTTPException(status_code=422, detail="key is required")
    if len(value) > 512:
        raise HTTPException(status_code=422, detail="value too long")
    store = _observability(request)
    item = store.set_config(charge_point_id, key, value)
    return {"item": item}


@router.get("/api/control/stream")
async def control_stream(request: Request) -> StreamingResponse:
    store = _observability(request)
    queue = store.subscribe()

    async def event_generator():
        try:
            while True:
                if await request.is_disconnected():
                    break
                try:
                    item = await asyncio.wait_for(queue.get(), timeout=12.0)
                    payload = json.dumps(item, default=_to_jsonable)
                    yield f"data: {payload}\n\n"
                except asyncio.TimeoutError:
                    yield "event: ping\ndata: {}\n\n"
        finally:
            store.unsubscribe(queue)

    return StreamingResponse(event_generator(), media_type="text/event-stream")
