"""initial schema for ocpp 1.6j baseline

Revision ID: 20260324_000001
Revises: 
Create Date: 2026-03-24 00:00:01
"""
from __future__ import annotations

from alembic import op
import sqlalchemy as sa

# revision identifiers, used by Alembic.
revision = "20260324_000001"
down_revision = None
branch_labels = None
depends_on = None


cp_status_enum = sa.Enum("OFFLINE", "ONLINE", name="cp_connection_status")
transaction_status_enum = sa.Enum("ACTIVE", "COMPLETED", name="transaction_status")


def upgrade() -> None:
    cp_status_enum.create(op.get_bind(), checkfirst=True)
    transaction_status_enum.create(op.get_bind(), checkfirst=True)

    op.create_table(
        "charge_points",
        sa.Column("id", sa.String(length=64), primary_key=True),
        sa.Column("vendor", sa.String(length=128), nullable=True),
        sa.Column("model", sa.String(length=128), nullable=True),
        sa.Column("firmware_version", sa.String(length=128), nullable=True),
        sa.Column("connection_status", cp_status_enum, nullable=False),
        sa.Column("last_seen_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
    )

    op.create_table(
        "connector_status_events",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("charge_point_id", sa.String(length=64), sa.ForeignKey("charge_points.id", ondelete="CASCADE"), nullable=False),
        sa.Column("connector_id", sa.Integer(), nullable=False),
        sa.Column("status", sa.String(length=64), nullable=False),
        sa.Column("error_code", sa.String(length=64), nullable=False),
        sa.Column("info", sa.Text(), nullable=True),
        sa.Column("event_at", sa.DateTime(timezone=True), nullable=False),
    )

    op.create_table(
        "transactions",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("ocpp_transaction_id", sa.Integer(), nullable=False),
        sa.Column("charge_point_id", sa.String(length=64), sa.ForeignKey("charge_points.id", ondelete="CASCADE"), nullable=False),
        sa.Column("connector_id", sa.Integer(), nullable=False),
        sa.Column("id_tag", sa.String(length=64), nullable=False),
        sa.Column("meter_start", sa.Integer(), nullable=False),
        sa.Column("meter_stop", sa.Integer(), nullable=True),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("ended_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("stop_reason", sa.String(length=64), nullable=True),
        sa.Column("status", transaction_status_enum, nullable=False),
    )

    op.create_table(
        "meter_values",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("charge_point_id", sa.String(length=64), sa.ForeignKey("charge_points.id", ondelete="CASCADE"), nullable=False),
        sa.Column("transaction_id", sa.Integer(), sa.ForeignKey("transactions.id"), nullable=True),
        sa.Column("connector_id", sa.Integer(), nullable=False),
        sa.Column("measured_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("measurand", sa.String(length=128), nullable=True),
        sa.Column("unit", sa.String(length=32), nullable=True),
        sa.Column("value", sa.Float(), nullable=False),
    )

    op.create_index("ix_tx_cp_ocpp_tx", "transactions", ["charge_point_id", "ocpp_transaction_id"], unique=True)
    op.create_index("ix_transactions_ocpp_transaction_id", "transactions", ["ocpp_transaction_id"], unique=False)
    op.create_index("ix_status_cp_connector_at", "connector_status_events", ["charge_point_id", "connector_id"], unique=False)
    op.create_index("ix_meter_cp_at", "meter_values", ["charge_point_id", "measured_at"], unique=False)


def downgrade() -> None:
    op.drop_index("ix_meter_cp_at", table_name="meter_values")
    op.drop_index("ix_status_cp_connector_at", table_name="connector_status_events")
    op.drop_index("ix_transactions_ocpp_transaction_id", table_name="transactions")
    op.drop_index("ix_tx_cp_ocpp_tx", table_name="transactions")

    op.drop_table("meter_values")
    op.drop_table("transactions")
    op.drop_table("connector_status_events")
    op.drop_table("charge_points")

    transaction_status_enum.drop(op.get_bind(), checkfirst=True)
    cp_status_enum.drop(op.get_bind(), checkfirst=True)
