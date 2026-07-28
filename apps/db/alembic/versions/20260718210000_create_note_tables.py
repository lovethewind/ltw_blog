"""创建私人笔记基础表。

Revision ID: 20260718210000
Revises: 20260715120000
Create Date: 2026-07-18 21:00:00
"""

from pathlib import Path
from typing import Sequence, Union

from alembic import op
from sqlalchemy import text

from apps.db.alembic.sql import load_sql_statements

revision: str = "20260718210000"
down_revision: Union[str, Sequence[str], None] = "20260715120000"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

MIGRATION_PATH = Path(__file__).resolve().parents[1] / "statements" / "20260718210000_create_note_tables.sql"
TABLE_NAMES = (
    "t_note_history",
    "t_note_tag_relation",
    "t_note",
    "t_note_tag",
    "t_note_folder",
)


def upgrade() -> None:
    """创建不含桌面端同步字段的笔记基础表。"""
    for statement in load_sql_statements(MIGRATION_PATH):
        op.execute(text(statement))


def downgrade() -> None:
    """按依赖逆序删除笔记基础表。"""
    for table_name in TABLE_NAMES:
        op.drop_table(table_name)
