"""inspect existing schema

Revision ID: 0da5a932bbbb
Revises: 
Create Date: 2026-12-18 20:04:18.771985

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = '0da5a932bbbb'
down_revision: Union[str, Sequence[str], None] = None
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema."""
    # ... all the generated op.alter_column statements ...


def downgrade() -> None:
    """Downgrade schema."""
    # ... all the generated reverse statements ...