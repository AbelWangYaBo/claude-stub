"""sites: 给 last_seen_at 和 blocked 建索引

网站列表按最近发现倒序分页时走 last_seen_at 的索引，不用每次把整张表排一遍。
统计被拦截的网站数量时走 blocked 的索引，只扫被拦截的那几条。

Revision ID: sites_20261203130843
Revises: sites_20261203115110
Create Date: 2026-12-03 13:08:43
"""
from alembic import op
import sqlalchemy as sa

# revision identifiers, used by Alembic.
revision = 'sites_20261203130843'
down_revision = 'sites_20261203115110'
branch_labels = None
depends_on = None


def upgrade() -> None:
    """Upgrade schema."""
    # IF NOT EXISTS：索引已经存在时这条迁移重复执行也不会出错。
    op.create_index(op.f('ix_sites_blocked'), 'sites', ['blocked'], unique=False, if_not_exists=True)
    op.create_index(op.f('ix_sites_last_seen_at'), 'sites', ['last_seen_at'], unique=False, if_not_exists=True)


def downgrade() -> None:
    """Downgrade schema."""
    op.drop_index(op.f('ix_sites_last_seen_at'), table_name='sites', if_exists=True)
    op.drop_index(op.f('ix_sites_blocked'), table_name='sites', if_exists=True)
