# OCPP 1.6J CSMS + Virtual Charger (FastAPI)

This project now has a production-shaped baseline for:
- CSMS server (OCPP 1.6J over WebSocket)
- Virtual charger simulator (OCPP 1.6J client)
- FastAPI admin + JSON endpoints
- SQLAlchemy ORM + Alembic migrations
- Redis event publishing hooks
- Docker Compose runtime

## Project Structure

```text
src/
  api/
    main.py
    routes.py
    templates/dashboard.html
    templates/control_plane.html
    static/admin.css
    static/control-plane.css
    static/control-plane.js
  csms/
    main.py
    config.py
    ocpp_router.py
    charge_point_handler.py
    events.py
    observability.py
  db/
    models.py
    sessions.py
    migrations.py
  shared/
    enums.py
    utils.py
alembic/
  env.py
  versions/20260324_000001_initial_schema.py
alembic.ini
docker-compose.yml
Dockerfile
```

## Run Locally

1. Install dependencies:
```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
```

2. Start server:
```bash
uvicorn src.csms.main:app --reload --host 0.0.0.0 --port 8000
```

3. Open admin dashboard:
- `http://localhost:8000/admin`
- `http://localhost:8000/control-plane`

## Docker Compose

```bash
docker compose up --build
```

Services:
- `csms`: FastAPI app with OCPP endpoint `ws://localhost:8000/ocpp/{charge_point_id}`
- `redis`: Event bus backing channel `ocpp.events`

## Environment Variables

- `DATABASE_URL`: Neon or local DB URL (e.g. `postgresql+psycopg2://...`)
- `REDIS_URL`: Redis connection string
- `AUTO_MIGRATE`: `true/false`, run Alembic upgrade at startup
- `OCPP_SUBPROTOCOL`: `ocpp1.6`
- `OCPP_WS_PATH`: default `/ocpp`
- `HEARTBEAT_INTERVAL_SECONDS`: CSMS heartbeat interval

Starter env file: `.env/server.env.example`

## API Endpoints

- `GET /health`
- `GET /api/charge-points`
- `GET /api/transactions`
- `GET /admin` (SSR dashboard)
- `GET /control-plane` (new control plane UI)
- `WS /ocpp/{charge_point_id}` (OCPP 1.6J)

## Control Plane Dashboard

The new control-plane dashboard is a learning-focused OCPP 1.6J console with:
- Fleet KPI overview and filterable fleet table
- Charge point detail + health + telemetry + transactions
- Command center for server-initiated OCPP commands
- Raw OCPP message explorer (CALL/CALLRESULT/CALLERROR)
- Event/fault timeline and configuration editor
- Real-time updates via SSE stream

### UI Pages (Single SPA-like Layout)

- Fleet Overview
- Live Telemetry
- Heartbeat & Health
- Transactions
- Commands & Control
- Raw OCPP Messages
- Events & Faults
- Configuration

### Backend Data APIs

- `GET /api/control/fleet/summary`
- `GET /api/control/fleet/charge-points`
- `GET /api/control/charge-points/{charge_point_id}`
- `GET /api/control/charge-points/{charge_point_id}/telemetry?range=5m|15m|1h|24h&measurand=...`
- `GET /api/control/charge-points/{charge_point_id}/health`
- `GET /api/control/charge-points/{charge_point_id}/transactions`
- `GET /api/control/transactions/{transaction_id}`
- `GET /api/control/messages`
- `GET /api/control/charge-points/{charge_point_id}/messages`
- `GET /api/control/events`
- `GET /api/control/commands/history`
- `POST /api/control/charge-points/{charge_point_id}/commands`
- `GET /api/control/charge-points/{charge_point_id}/configuration`
- `POST /api/control/charge-points/{charge_point_id}/configuration`
- `GET /api/control/stream` (SSE)

### Runtime Observability Store

`src/csms/observability.py` adds an in-memory event/message store used by the dashboard:
- Raw WebSocket/OCPP messages
- Runtime charge point transport/protocol state
- Command execution history
- Event/fault timeline
- Simple configuration key/value state

This store is intentionally lightweight and resets on service restart.

### Assumptions / Notes

- Commands are sent only to actively connected charge points (`app.state.active_connections`).
- Message/event history is in-memory (not persisted yet).
- Telemetry charts work with available meter values and include graceful empty states when data is missing.
