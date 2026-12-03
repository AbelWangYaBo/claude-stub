"""sites: 加 check_count 列，存放被预检查询过的累计次数

次数存在网站自己身上，读取时不用去数请求表；请求记录按上限清理后次数也不会丢。
已有的网站按请求表里现存的记录回填。

Revision ID: sites_20261203115110
Revises: requests_20261203115010
Create Date: 2026-12-03 11:51:10
"""
from alembic import op
import sqlalchemy as sa

# revision identifiers, used by Alembic.
revision = 'sites_20261203115110'
down_revision = 'requests_20261203115010'
branch_labels = None
depends_on = None


def upgrade() -> None:
    """Upgrade schema."""
    # SQLite 的 ADD COLUMN 不重写表。列带默认值 0，加完后旧行自动是 0，随后回填。
    with op.batch_alter_table('sites') as batch:
        batch.add_column(sa.Column('check_count', sa.Integer(), nullable=False, server_default=sa.text('0')))
    # 回填用相关子查询按行更新，重复执行结果相同。
    op.execute(
        'UPDATE sites SET check_count = '
        '(SELECT COUNT(*) FROM requests WHERE requests.domain = sites.host)'
    )


def downgrade() -> None:
    """Downgrade schema."""
    with op.batch_alter_table('sites') as batch:
        batch.drop_column('check_count')
