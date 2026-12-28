"""add partial indexes for active catalogue groups and memberships

Revision ID: c7d8e9f0a1b2
Revises: b6c7d8e9f0a1
Create Date: 2026-12-29 10:00:00.000000
"""
from __future__ import annotations

from typing import Sequence, Union

from alembic import op

revision: str = "c7d8e9f0a1b2"
down_revision: Union[str, None] = "b6c7d8e9f0a1"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    # Catalogue reads only ever look at active groups and active measured
    # memberships; inactive auto groups dominate the table between rebuilds.
    op.execute(
        "CREATE INDEX IF NOT EXISTS ix_product_groups_active "
        "ON product_groups (category, name) WHERE active"
    )
    op.execute(
        "CREATE INDEX IF NOT EXISTS ix_product_group_memberships_active_measured "
        "ON product_group_memberships (group_id) "
        "INCLUDE (retailer_sku_id, base_unit, confidence) "
        "WHERE active AND base_quantity IS NOT NULL"
    )
    op.execute(
        "CREATE INDEX IF NOT EXISTS ix_product_group_memberships_active_sku "
        "ON product_group_memberships (retailer_sku_id, group_id) WHERE active"
    )
    op.execute(
        "CREATE INDEX IF NOT EXISTS ix_retailer_skus_active_id "
        "ON retailer_skus (id) INCLUDE (retailer_id) WHERE active"
    )
    op.execute(
        "CREATE INDEX IF NOT EXISTS ix_locations_default "
        "ON locations (retailer_id) WHERE is_default"
    )


def downgrade() -> None:
    op.execute("DROP INDEX IF EXISTS ix_locations_default")
    op.execute("DROP INDEX IF EXISTS ix_retailer_skus_active_id")
    op.execute("DROP INDEX IF EXISTS ix_product_group_memberships_active_sku")
    op.execute("DROP INDEX IF EXISTS ix_product_group_memberships_active_measured")
    op.execute("DROP INDEX IF EXISTS ix_product_groups_active")
