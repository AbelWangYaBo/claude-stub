"""requests: 给 ts 和 domain 建索引

按天的查询都走 ts 的索引，请求表再大也不用逐行扫描。

Revision ID: requests_20261203115010
Revises: 20261203090000
Create Date: 2026-12-03 11:50:10
"""
from alembic import op
import sqlalchemy as sa

# revision identifiers, used by Alembic.
revision = 'requests_20261203115010'
down_revision = '20261203090000'
branch_labels = None
depends_on = None


def upgrade() -> None:
    """Upgrade schema."""
    # IF NOT EXISTS：索引已经存在时这条迁移重复执行也不会出错。
    op.create_index(op.f('ix_requests_ts'), 'requests', ['ts'], unique=False, if_not_exists=True)
    op.create_index(op.f('ix_requests_domain'), 'requests', ['domain'], unique=False, if_not_exists=True)


def downgrade() -> None:
    """Downgrade schema."""
    op.drop_index(op.f('ix_requests_domain'), table_name='requests', if_exists=True)
    op.drop_index(op.f('ix_requests_ts'), table_name='requests', if_exists=True)
