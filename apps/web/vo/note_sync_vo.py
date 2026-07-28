from datetime import datetime
from typing import Literal

from pydantic import Field

from apps.base.vo.base_vo import BaseVO
from apps.web.vo.note_content import NoteContent


class NoteSyncFolderVO(BaseVO):
    """桌面端文件夹同步数据。"""

    client_id: str = Field(min_length=1, max_length=64)
    server_id: int | None = None
    parent_client_id: str | None = Field(default=None, max_length=64)
    name: str = Field(min_length=1, max_length=100)
    sort_order: int = 0
    is_deleted: bool = False
    deleted_time: datetime | None = None
    deleted_root_client_id: str | None = Field(default=None, max_length=64)


class NoteSyncTagVO(BaseVO):
    """桌面端标签同步数据。"""

    client_id: str = Field(min_length=1, max_length=64)
    server_id: int | None = None
    name: str = Field(min_length=1, max_length=50)


class NoteSyncNoteVO(BaseVO):
    """桌面端笔记同步数据。"""

    client_id: str = Field(min_length=1, max_length=64)
    server_id: int | None = None
    folder_client_id: str | None = Field(default=None, max_length=64)
    title: str = Field(default="无标题笔记", max_length=100)
    content: NoteContent = ""
    is_pinned: bool = False
    is_deleted: bool = False
    deleted_time: datetime | None = None
    deleted_by_folder_client_id: str | None = Field(default=None, max_length=64)
    tag_client_ids: list[str] = Field(default_factory=list, max_length=12)
    base_update_time: datetime | None = None


class NoteSyncHistoryVO(BaseVO):
    """桌面端历史版本同步数据。"""

    client_id: str = Field(min_length=1, max_length=64)
    note_client_id: str = Field(min_length=1, max_length=64)
    title: str = Field(default="无标题笔记", max_length=100)
    content: NoteContent = ""
    folder_client_id: str | None = Field(default=None, max_length=64)
    tag_names: list[str] = Field(default_factory=list, max_length=12)
    created_at: datetime


class NoteSyncTombstoneVO(BaseVO):
    """桌面端永久删除同步墓碑。"""

    entity_type: Literal["folder", "tag", "note", "history"]
    client_id: str = Field(min_length=1, max_length=64)
    server_id: int | None = None


class NoteSyncPushVO(BaseVO):
    """桌面端批量同步请求。"""

    folders: list[NoteSyncFolderVO] = Field(default_factory=list, max_length=500)
    tags: list[NoteSyncTagVO] = Field(default_factory=list, max_length=500)
    notes: list[NoteSyncNoteVO] = Field(default_factory=list, max_length=1000)
    histories: list[NoteSyncHistoryVO] = Field(default_factory=list, max_length=5000)
    tombstones: list[NoteSyncTombstoneVO] = Field(default_factory=list, max_length=1000)
