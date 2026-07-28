from datetime import datetime

from sqlalchemy import BigInteger, Boolean, DateTime, Enum, Index, String, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from apps.base.core.sqlalchemy.base_model import BaseModel
from apps.base.enum.source import SourceOwnerTypeEnum, SourceStatusEnum


class Source(BaseModel):
    """
    定期删除已不再使用的资源。
    """

    __tablename__ = "t_source"
    __table_args__ = (
        Index("idx_source_user_object_key", "user_id", "object_key"),
        Index("idx_source_cleanup", "status", "delete_after", "create_time"),
        Index("idx_user_id_url", "user_id", "url"),
        {"comment": "资源表"},
    )

    user_id: Mapped[int] = mapped_column(BigInteger, comment="用户id")
    url: Mapped[str] = mapped_column(String(256), comment="url")
    object_key: Mapped[str | None] = mapped_column(String(512), nullable=True, comment="OSS 对象路径")
    source_type: Mapped[str] = mapped_column(String(32), default="other", comment="资源类型")
    status: Mapped[SourceStatusEnum] = mapped_column(
        Enum(
            SourceStatusEnum,
            values_callable=lambda enum_type: [item.value for item in enum_type],
            native_enum=False,
            length=32,
            validate_strings=True,
        ),
        default=SourceStatusEnum.PENDING,
        comment="资源状态",
    )
    delete_after: Mapped[datetime | None] = mapped_column(DateTime, nullable=True, comment="允许物理删除时间")
    is_deleted: Mapped[bool] = mapped_column(Boolean, default=False, comment="是否已删除(实现逻辑删除)")


class SourceReference(BaseModel):
    """资源与业务对象的引用关系。"""

    __tablename__ = "t_source_reference"
    __table_args__ = (
        UniqueConstraint(
            "source_id",
            "owner_type",
            "owner_id",
            "reference_type",
            name="uk_source_reference_owner",
        ),
        Index("idx_source_reference_owner", "owner_type", "owner_id"),
        Index("idx_source_reference_source", "source_id"),
        {"comment": "资源引用表"},
    )

    source_id: Mapped[int] = mapped_column(BigInteger, nullable=False, comment="资源 ID")
    owner_type: Mapped[SourceOwnerTypeEnum] = mapped_column(
        Enum(
            SourceOwnerTypeEnum,
            values_callable=lambda enum_type: [item.value for item in enum_type],
            native_enum=False,
            length=32,
            validate_strings=True,
        ),
        nullable=False,
        comment="业务对象类型",
    )
    owner_id: Mapped[int] = mapped_column(BigInteger, nullable=False, comment="业务对象 ID")
    reference_type: Mapped[str] = mapped_column(String(32), nullable=False, comment="引用类型")
