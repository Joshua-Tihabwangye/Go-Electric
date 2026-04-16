from __future__ import annotations

from alembic import command
from alembic.config import Config


def _alembic_config() -> Config:
    return Config("alembic.ini")


def upgrade_head() -> None:
    command.upgrade(_alembic_config(), "head")


def downgrade_one() -> None:
    command.downgrade(_alembic_config(), "-1")
