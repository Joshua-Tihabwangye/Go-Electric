from __future__ import annotations

import asyncio
from collections import deque
from datetime import datetime
import json
from typing import Any
from uuid import uuid4

from src.shared.utils import utcnow


MESSAGE_TYPE_LABELS = {
    2: "CALL",
    3: "CALLRESULT",
    4: "CALLERROR",
}

DEFAULT_CONFIG: dict[str, str] = {
    "HeartbeatInterval": "60",
    "MeterValueSampleInterval": "30",
    "MeterValuesSampledData": "Energy.Active.Import.Register,Power.Active.Import,Voltage,Current.Import",
    "ClockAlignedDataInterval": "0",
    "MeterValuesAlignedData": "Energy.Active.Import.Register",
    "StopTxnSampledData": "Energy.Active.Import.Register",
    "StopTxnAlignedData": "Energy.Active.Import.Register",
}


def _to_iso(value: datetime | None = None) -> str:
    return (value or utcnow()).isoformat()


def _extract_first(payload: Any, *keys: str) -> Any:
    if not isinstance(payload, dict):
        return None
    for key in keys:
        if key in payload:
            return payload[key]
    return None


def _to_int(value: Any, fallback: int | None = None) -> int | None:
    try:
        return int(value)
    except Exception:
        return fallback


class ObservabilityStore:
    """
    In-memory runtime store for UI diagnostics and learning-focused observability.
    """

    def __init__(self) -> None:
        self.messages: deque[dict[str, Any]] = deque(maxlen=4000)
        self.events: deque[dict[str, Any]] = deque(maxlen=4000)
        self.commands: deque[dict[str, Any]] = deque(maxlen=1500)
        self.command_index: dict[str, dict[str, Any]] = {}
        self.runtime: dict[str, dict[str, Any]] = {}
        self.pending_actions: dict[tuple[str, str], dict[str, Any]] = {}
        self.config_values: dict[str, dict[str, dict[str, Any]]] = {}
        self._subscribers: set[asyncio.Queue[dict[str, Any]]] = set()

    def _runtime_state(self, charge_point_id: str) -> dict[str, Any]:
        state = self.runtime.get(charge_point_id)
        if state is not None:
            return state
        state = {
            "charge_point_id": charge_point_id,
            "transport_connected": False,
            "registration_status": "pending",
            "reconnect_count": 0,
            "disconnect_count": 0,
            "command_success_count": 0,
            "command_failure_count": 0,
            "command_timeout_count": 0,
            "protocol_error_count": 0,
            "message_failure_count": 0,
            "first_connected_at": None,
            "last_connected_at": None,
            "last_disconnected_at": None,
            "last_message_at": None,
            "last_heartbeat_req_at": None,
            "last_heartbeat_conf_at": None,
            "last_boot_notification_req_at": None,
            "last_boot_notification_conf_at": None,
            "last_successful_response_at": None,
            "last_protocol_exchange_at": None,
            "last_meter_value_at": None,
            "last_meter_values_at": None,
            "last_status_notification_at": None,
            "last_start_transaction_at": None,
            "last_stop_transaction_at": None,
            "last_command_at": None,
            "last_command_success_at": None,
            "last_disconnect_reason": None,
            "expected_heartbeat_interval_seconds": _to_int(DEFAULT_CONFIG.get("HeartbeatInterval"), 60) or 60,
            "ws_health": "unknown",
            "ws_latency_ms": None,
            "last_error": None,
        }
        self.runtime[charge_point_id] = state
        return state

    def _emit(self, event_type: str, payload: dict[str, Any]) -> None:
        event = {"type": event_type, "payload": payload, "timestamp": _to_iso()}
        for queue in list(self._subscribers):
            if queue.full():
                try:
                    queue.get_nowait()
                except Exception:
                    pass
            try:
                queue.put_nowait(event)
            except Exception:
                self._subscribers.discard(queue)

    def subscribe(self) -> asyncio.Queue[dict[str, Any]]:
        queue: asyncio.Queue[dict[str, Any]] = asyncio.Queue(maxsize=200)
        self._subscribers.add(queue)
        return queue

    def unsubscribe(self, queue: asyncio.Queue[dict[str, Any]]) -> None:
        self._subscribers.discard(queue)

    def add_event(
        self,
        event_type: str,
        charge_point_id: str | None,
        severity: str = "info",
        details: dict[str, Any] | None = None,
        transaction_id: int | None = None,
    ) -> None:
        event = {
            "id": str(uuid4()),
            "timestamp": _to_iso(),
            "event_type": event_type,
            "severity": severity,
            "charge_point_id": charge_point_id,
            "transaction_id": transaction_id,
            "details": details or {},
        }
        self.events.append(event)
        self._emit("event", event)

    def record_connection(self, charge_point_id: str, connected: bool, reason: str | None = None) -> None:
        state = self._runtime_state(charge_point_id)
        now = _to_iso()
        if connected:
            state["transport_connected"] = True
            if state.get("first_connected_at") is None:
                state["first_connected_at"] = now
            state["last_connected_at"] = now
            state["reconnect_count"] = int(state["reconnect_count"]) + 1
            state["ws_health"] = "healthy"
            self.add_event("transport.connected", charge_point_id, "info", {"reason": reason})
        else:
            state["transport_connected"] = False
            state["last_disconnected_at"] = now
            state["disconnect_count"] = int(state["disconnect_count"]) + 1
            state["last_disconnect_reason"] = reason
            state["ws_health"] = "degraded"
            self.add_event("transport.disconnected", charge_point_id, "warning", {"reason": reason})
        self._emit("runtime", {"charge_point_id": charge_point_id, "runtime": state})

    def record_command_start(
        self,
        charge_point_id: str,
        command: str,
        request_payload: dict[str, Any],
    ) -> str:
        command_id = str(uuid4())
        item = {
            "id": command_id,
            "timestamp": _to_iso(),
            "started_at": _to_iso(),
            "charge_point_id": charge_point_id,
            "command": command,
            "request_payload": request_payload,
            "status": "pending",
            "accepted": None,
            "duration_ms": None,
            "response": None,
            "error": None,
            "completed_at": None,
        }
        self.commands.appendleft(item)
        self.command_index[command_id] = item
        state = self._runtime_state(charge_point_id)
        state["last_command_at"] = item["started_at"]
        self._emit("command", item)
        return command_id

    def record_command_result(
        self,
        command_id: str,
        success: bool,
        duration_ms: int,
        response: dict[str, Any] | None = None,
        error: str | None = None,
        timeout: bool = False,
    ) -> None:
        item = self.command_index.get(command_id)
        if item is None:
            return
        item["status"] = "success" if success else "failed"
        item["accepted"] = bool(success)
        item["duration_ms"] = duration_ms
        item["response"] = response
        item["error"] = error
        item["completed_at"] = _to_iso()
        state = self._runtime_state(item["charge_point_id"])
        if success:
            state["command_success_count"] = int(state["command_success_count"]) + 1
            state["last_successful_response_at"] = _to_iso()
            state["last_command_success_at"] = _to_iso()
        else:
            state["command_failure_count"] = int(state["command_failure_count"]) + 1
            if timeout:
                state["command_timeout_count"] = int(state["command_timeout_count"]) + 1
            state["last_error"] = error
            state["ws_health"] = "degraded"
        self._emit("command", item)
        self._emit("runtime", {"charge_point_id": item["charge_point_id"], "runtime": state})

    def record_message(self, charge_point_id: str, direction: str, raw_message: str) -> dict[str, Any]:
        now = utcnow()
        matched_pending: dict[str, Any] | None = None
        message: dict[str, Any] = {
            "id": str(uuid4()),
            "timestamp": _to_iso(now),
            "charge_point_id": charge_point_id,
            "direction": direction,
            "message_type": "UNKNOWN",
            "message_type_id": None,
            "message_id": None,
            "action": None,
            "connector_id": None,
            "transaction_id": None,
            "validation_status": "invalid_json",
            "raw": raw_message,
            "payload": None,
        }
        try:
            envelope = json.loads(raw_message)
            if isinstance(envelope, list) and envelope:
                message_type_id = int(envelope[0])
                message["message_type_id"] = message_type_id
                message["message_type"] = MESSAGE_TYPE_LABELS.get(message_type_id, "UNKNOWN")
                if len(envelope) > 1:
                    message["message_id"] = str(envelope[1])
                if message_type_id == 2 and len(envelope) > 3:
                    message["action"] = envelope[2]
                    message["payload"] = envelope[3]
                    self.pending_actions[(charge_point_id, str(envelope[1]))] = {
                        "action": envelope[2],
                        "direction": direction,
                        "started_at": now,
                    }
                elif message_type_id in (3, 4) and len(envelope) > 2:
                    message["payload"] = envelope[2]
                    pending = self.pending_actions.pop((charge_point_id, str(envelope[1])), None)
                    if pending is not None:
                        matched_pending = pending
                        message["action"] = pending.get("action")
                message["validation_status"] = "valid"
        except Exception:
            pass

        payload = message.get("payload")
        message["connector_id"] = _extract_first(payload, "connectorId", "connector_id")
        message["transaction_id"] = _extract_first(payload, "transactionId", "transaction_id")

        state = self._runtime_state(charge_point_id)
        state["last_message_at"] = message["timestamp"]
        action = message.get("action")
        if action == "BootNotification":
            if direction == "incoming":
                state["last_boot_notification_req_at"] = message["timestamp"]
            else:
                state["last_boot_notification_conf_at"] = message["timestamp"]
        if action == "Heartbeat":
            if direction == "incoming":
                state["last_heartbeat_req_at"] = message["timestamp"]
            else:
                state["last_heartbeat_conf_at"] = message["timestamp"]
                state["last_successful_response_at"] = message["timestamp"]
        if action == "BootNotification" and direction == "outgoing" and isinstance(payload, dict):
            state["registration_status"] = str(_extract_first(payload, "status") or "pending").lower()
            heartbeat_interval = _to_int(_extract_first(payload, "interval"), None)
            if heartbeat_interval is not None and heartbeat_interval > 0:
                state["expected_heartbeat_interval_seconds"] = heartbeat_interval
        if action == "StatusNotification" and direction == "incoming":
            state["last_status_notification_at"] = message["timestamp"]
        if action == "MeterValues" and direction == "incoming":
            state["last_meter_value_at"] = message["timestamp"]
            state["last_meter_values_at"] = message["timestamp"]
        if action == "StartTransaction" and direction == "incoming":
            state["last_start_transaction_at"] = message["timestamp"]
        if action == "StopTransaction" and direction == "incoming":
            state["last_stop_transaction_at"] = message["timestamp"]
        if message["message_type"] == "CALLERROR":
            state["last_error"] = f"CALLERROR for {action or 'unknown'}"
            state["ws_health"] = "degraded"
            state["protocol_error_count"] = int(state.get("protocol_error_count", 0)) + 1
        if message["validation_status"] != "valid":
            state["message_failure_count"] = int(state.get("message_failure_count", 0)) + 1
        if message["validation_status"] == "valid":
            state["last_protocol_exchange_at"] = message["timestamp"]
            if matched_pending is not None and isinstance(matched_pending.get("started_at"), datetime):
                latency_ms = max(0.0, (now - matched_pending["started_at"]).total_seconds() * 1000.0)
                current_latency = state.get("ws_latency_ms")
                if current_latency is None:
                    state["ws_latency_ms"] = int(round(latency_ms))
                else:
                    state["ws_latency_ms"] = int(round((float(current_latency) * 0.7) + (latency_ms * 0.3)))

        self.messages.appendleft(message)
        self._emit("message", message)
        return message

    def list_messages(self, limit: int = 200) -> list[dict[str, Any]]:
        return list(self.messages)[:limit]

    def list_events(self, limit: int = 200) -> list[dict[str, Any]]:
        return list(self.events)[:limit]

    def list_commands(self, limit: int = 200) -> list[dict[str, Any]]:
        return list(self.commands)[:limit]

    def get_runtime(self, charge_point_id: str | None = None) -> dict[str, Any] | list[dict[str, Any]]:
        if charge_point_id is None:
            return list(self.runtime.values())
        return self._runtime_state(charge_point_id)

    def get_config(self, charge_point_id: str) -> list[dict[str, Any]]:
        store = self.config_values.setdefault(charge_point_id, {})
        if not store:
            for key, value in DEFAULT_CONFIG.items():
                store[key] = {"key": key, "value": value, "updated_at": _to_iso()}
        return sorted(store.values(), key=lambda item: item["key"])

    def set_config(self, charge_point_id: str, key: str, value: str) -> dict[str, Any]:
        store = self.config_values.setdefault(charge_point_id, {})
        item = {"key": key, "value": value, "updated_at": _to_iso()}
        store[key] = item
        if str(key).lower() == "heartbeatinterval":
            state = self._runtime_state(charge_point_id)
            heartbeat_interval = _to_int(value, None)
            if heartbeat_interval is not None and heartbeat_interval > 0:
                state["expected_heartbeat_interval_seconds"] = heartbeat_interval
        self.add_event(
            "configuration.changed",
            charge_point_id,
            "info",
            {"key": key, "value": value},
        )
        self._emit("config", {"charge_point_id": charge_point_id, "item": item})
        return item
