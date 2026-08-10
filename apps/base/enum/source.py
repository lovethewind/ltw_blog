from enum import StrEnum


class SourceStatusEnum(StrEnum):
    """资源生命周期状态。"""

    PENDING = "pending"
    ACTIVE = "active"
    PENDING_DELETE = "pending_delete"


class SourceOwnerTypeEnum(StrEnum):
    """资源引用所属业务对象类型。"""

    ARTICLE = "article"
    NOTE = "note"
    NOTE_HISTORY = "note_history"
    PICTURE = "picture"
    PICTURE_ALBUM = "picture_album"
    USER_PROFILE = "user_profile"
    WEBSITE = "website"
    LINK = "link"
