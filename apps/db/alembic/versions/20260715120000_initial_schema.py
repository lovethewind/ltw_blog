"""创建接入 Alembic 前的完整基础结构。

Revision ID: 20260715120000
Revises:
Create Date: 2026-07-15 12:00:00
"""

from pathlib import Path
from typing import Sequence, Union

from alembic import op
from sqlalchemy import text

from apps.db.alembic.sql import load_sql_statements

revision: str = "20260715120000"
down_revision: Union[str, Sequence[str], None] = None
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

MIGRATION_PATH = Path(__file__).resolve().parents[1] / "statements" / "20260715120000_initial_schema.sql"
TABLE_NAMES = (
    "t_contact_apply_record",
    "t_chat_group_member",
    "t_chat_group",
    "t_chat_message",
    "t_conversation",
    "t_contact",
    "t_notice",
    "t_source",
    "t_website_category",
    "t_website",
    "t_picture_album",
    "t_picture",
    "t_message",
    "t_link",
    "t_job",
    "t_action_count",
    "t_action",
    "t_config",
    "t_comment",
    "t_tag",
    "t_category",
    "t_article",
    "t_role_menu",
    "t_menu",
    "t_user_role",
    "t_role",
    "t_user_settings",
    "t_user_restriction",
    "t_user",
)


def upgrade() -> None:
    """创建接入 Alembic 前已存在的完整基础表结构。"""
    for statement in load_sql_statements(MIGRATION_PATH):
        op.execute(text(statement))


def downgrade() -> None:
    """按依赖逆序删除基础表结构。"""
    for table_name in TABLE_NAMES:
        op.drop_table(table_name)
