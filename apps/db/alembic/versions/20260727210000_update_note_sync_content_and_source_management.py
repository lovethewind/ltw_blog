"""合并笔记同步、正文扩容和资源引用管理变更。

Revision ID: 20260727210000
Revises: 20260718210000
Create Date: 2026-07-27 21:00:00
"""

from pathlib import Path
from typing import Sequence, Union

from alembic import op
from sqlalchemy import text

from apps.db.alembic.sql import load_sql_statements

revision: str = "20260727210000"
down_revision: Union[str, Sequence[str], None] = "20260718210000"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

MIGRATION_PATH = (
    Path(__file__).resolve().parents[1]
    / "statements"
    / "20260727210000_update_note_sync_content_and_source_management.sql"
)


def upgrade() -> None:
    """执行四项尚未上线的合并结构变更和数据回填。"""
    for statement in load_sql_statements(MIGRATION_PATH):
        op.execute(text(statement))


def downgrade() -> None:
    """回退资源引用、正文扩容和同步幂等字段。"""
    op.drop_table("t_source_reference")
    op.execute(text("""
            ALTER TABLE t_source
                DROP INDEX idx_source_cleanup,
                DROP INDEX idx_source_user_object_key,
                DROP COLUMN delete_after,
                DROP COLUMN status,
                DROP COLUMN source_type,
                DROP COLUMN object_key
            """))
    op.execute(text("ALTER TABLE t_note_history MODIFY COLUMN content TEXT NOT NULL COMMENT '历史 Markdown 内容'"))
    op.execute(text("ALTER TABLE t_note MODIFY COLUMN content TEXT NOT NULL COMMENT 'Markdown 内容'"))
    for table_name, index_name in (
        ("t_note_history", "uk_note_history_user_client"),
        ("t_note_tag", "uk_note_tag_user_client"),
        ("t_note_folder", "uk_note_folder_user_client"),
        ("t_note", "uk_note_user_client"),
    ):
        op.execute(text(f"ALTER TABLE {table_name} DROP INDEX {index_name}, DROP COLUMN client_id"))
