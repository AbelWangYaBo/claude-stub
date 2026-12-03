"""counters: 网站数量改由计数器和触发器维护

数网站总数时不再扫描 sites 表，网站再多都是常数时间。
新建 counters 表，两行：sites_total 和 sites_blocked，按 sites 表里现有的数据回填。
再在 sites 表上挂三个触发器，插入、删除、改拦截状态时自动增减。

Revision ID: counters_20261203132453
Revises: sites_20261203130843
Create Date: 2026-12-03 13:24:53
"""
from alembic import op
import sqlalchemy as sa

from claude_stub.db import SITE_COUNTER_TRIGGER_NAMES, SITE_COUNTER_TRIGGERS, SITES_BLOCKED, SITES_TOTAL

# revision identifiers, used by Alembic.
revision = 'counters_20261203132453'
down_revision = 'sites_20261203130843'
branch_labels = None
depends_on = None


def upgrade() -> None:
    """Upgrade schema."""
    op.create_table(
        'counters',
        sa.Column('name', sa.Text(), nullable=False),
        sa.Column('value', sa.Integer(), server_default=sa.text('0'), nullable=False),
        sa.PrimaryKeyConstraint('name'),
        if_not_exists=True,  # 表已经存在时不做任何事
    )
    # 回填按 sites 表当前的数据算一遍，重复执行结果相同。
    op.execute(f"INSERT OR REPLACE INTO counters (name, value) SELECT '{SITES_TOTAL}', COUNT(*) FROM sites")
    op.execute(
        f"INSERT OR REPLACE INTO counters (name, value) "
        f"SELECT '{SITES_BLOCKED}', COUNT(*) FROM sites WHERE blocked = 1"
    )
    for trigger in SITE_COUNTER_TRIGGERS:
        op.execute(trigger)


def downgrade() -> None:
    """Downgrade schema."""
    for name in SITE_COUNTER_TRIGGER_NAMES:
        op.execute(f'DROP TRIGGER IF EXISTS {name}')
    op.drop_table('counters')
