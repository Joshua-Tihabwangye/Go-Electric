"""
OCPP WEBSOCKET ROUTER
While the 'routes.py' file handles normal web pages, THIS file handles 
the special "WebSockets" used by the physical chargers.

A WebSocket is like a permanent phone call between the charger and our server.
They can both talk to each other at any time, which is perfect for real-time charging.
"""

from __future__ import annotations

from contextlib import suppress
import logging
from typing import Any

# WebSocket is a special FastAPI type for these permanent connections.
from fastapi import APIRouter, WebSocket, WebSocketDisconnect, status

from src.csms.charge_point_handler import ChargePointHandler
from src.csms.config import get_settings
from src.csms.observability import ObservabilityStore

logger = logging.getLogger(__name__)
settings = get_settings()

router = APIRouter(tags=["ocpp"])


class OcppWebSocketAdapter:
    """Adapter to bridge FastAPI WebSocket API to the interface expected by `ocpp`."""

    def __init__(self, websocket: WebSocket, charge_point_id: str, observability: ObservabilityStore) -> None:
        self.websocket = websocket
        self.charge_point_id = charge_point_id
        self.observability = observability

    async def recv(self) -> str:
        message = await self.websocket.receive_text()
        self.observability.record_message(self.charge_point_id, "incoming", message)
        return message

    async def send(self, message: str) -> None:
        self.observability.record_message(self.charge_point_id, "outgoing", message)
        await self.websocket.send_text(message)

    async def close(self, code: int = status.WS_1000_NORMAL_CLOSURE, reason: str | None = None) -> None:
        await self.websocket.close(code=code, reason=reason)


def _requested_subprotocols(websocket: WebSocket) -> set[str]:
    """
    HELPERS: Chargers tell us which versions of OCPP they speak (subprotocols).
    We need to check this list to make sure we speak the same language.
    """
    header_value = websocket.headers.get("sec-websocket-protocol", "")
    if not header_value:
        return set()
    return {entry.strip() for entry in header_value.split(",") if entry.strip()}


@router.websocket(f"{settings.ocpp_ws_path}/{{charge_point_id}}")
async def ocpp_websocket(websocket: WebSocket, charge_point_id: str) -> None:
    """
    THE CHARGER GATEWAY: This is the entry point for every physical charger.
    When a charger "calls" our server, it lands here.
    """
    
    # 1. Handshake: Check if the charger speaks OCPP 1.6J.
    protocols = _requested_subprotocols(websocket)
    logger.info(
        "ocpp ws connect",
        extra={
            "charge_point_id": charge_point_id,
            "path": websocket.url.path,
            "client": str(websocket.client),
            "requested_subprotocols": sorted(protocols),
        },
    )
    if settings.ocpp_subprotocol not in protocols:
        # If they don't speak our language, hang up.
        logger.warning(
            "ocpp ws subprotocol mismatch",
            extra={
                "charge_point_id": charge_point_id,
                "requested_subprotocols": sorted(protocols),
                "expected_subprotocol": settings.ocpp_subprotocol,
            },
        )
        await websocket.close(code=status.WS_1002_PROTOCOL_ERROR)
        return

    # 2. Accept the call.
    await websocket.accept(subprotocol=settings.ocpp_subprotocol)
    logger.info(
        "ocpp ws accepted",
        extra={"charge_point_id": charge_point_id, "subprotocol": settings.ocpp_subprotocol},
    )

    handler: ChargePointHandler | None = None
    observability: ObservabilityStore = websocket.app.state.observability
    try:
        # 3. Create a HANDLER:
        # For every single charger that connects, we create a specific 'ChargePointHandler'
        # object that stays alive as long as the charger is connected.
        handler = ChargePointHandler(
            charge_point_id=charge_point_id,
            websocket=OcppWebSocketAdapter(websocket, charge_point_id, observability),
            session_factory=websocket.app.state.session_factory,
            event_bus=websocket.app.state.event_bus,
            heartbeat_interval_seconds=settings.heartbeat_interval_seconds,
            observability=observability,
        )

        # 4. Stay organized:
        # We add this charger to our "Active Connections" list so the dashboard can see it.
        active: dict[str, Any] = websocket.app.state.active_connections
        active[charge_point_id] = handler

        logger.info("ocpp lifecycle stage=on_connect", extra={"charge_point_id": charge_point_id})
        observability.record_connection(charge_point_id, connected=True)
        await handler.on_connect()
        # 5. START: This line keeps the connection alive and waits for messages.
        logger.info("ocpp lifecycle stage=start_loop", extra={"charge_point_id": charge_point_id})
        await handler.start()
    except WebSocketDisconnect as exc:
        # This happens if the charger is unplugged or loses internet.
        logger.info(
            "charge point disconnected",
            extra={"charge_point_id": charge_point_id, "code": getattr(exc, "code", None)},
        )
        observability.record_connection(charge_point_id, connected=False, reason=f"disconnect:{getattr(exc, 'code', None)}")
    except Exception as exc:  # pragma: no cover - runtime integration path
        # Something went wrong in the middle of talking.
        logger.exception("charge point processing failed", extra={"charge_point_id": charge_point_id})
        observability.record_connection(charge_point_id, connected=False, reason=f"error:{type(exc).__name__}")
        with suppress(Exception):
            reason = f"{type(exc).__name__}: {exc}"
            await websocket.close(code=status.WS_1011_INTERNAL_ERROR, reason=reason[:120])
    finally:
        logger.info("ocpp ws closing", extra={"charge_point_id": charge_point_id})
        # When the connection ends (whatever the reason), clean up.
        active = getattr(websocket.app.state, "active_connections", {})
        active.pop(charge_point_id, None)
        if handler is not None:
            with suppress(Exception):
                await handler.on_disconnect()
