# @Time    : 2024/9/3 14:05
# @Author  : frank
# @File    : picture_service.py
import asyncio
from typing import Any, Optional

from sqlalchemy import delete, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from apps.base.core.depend_inject import Autowired, Component
from apps.base.core.sqlalchemy.db_helper import db
from apps.base.enum.action import ObjectTypeEnum
from apps.base.enum.common import CheckStatusEnum
from apps.base.enum.error_code import ErrorCode
from apps.base.enum.picture import AlbumTypeEnum
from apps.base.enum.source import SourceOwnerTypeEnum
from apps.base.exception.my_exception import MyException
from apps.base.models.comment import Comment
from apps.base.models.picture import Picture, PictureAlbum
from apps.base.service.source_service import SourceService
from apps.base.utils.picture_util import PictureUtil
from apps.web.core.context_vars import ContextVars
from apps.web.dao.user_dao import UserDao
from apps.web.dto.picture_dto import PictureAlbumDTO, PictureDTO
from apps.web.dto.user_dto import UserBaseInfoDTO
from apps.web.utils.redis_util import WebRedisUtil
from apps.web.utils.ws_util import manager
from apps.web.vo.batch_vo import BatchVO
from apps.web.vo.picture_vo import (
    PictureAddVO,
    PictureAlbumAddVO,
    PictureAlbumUpdateVO,
    PictureQueryVO,
    PictureUpdateVO,
)


@Component()
class PictureService:
    DEFAULT_PICTURE_ORDERING = ["-id"]
    PICTURE_ORDERING_MAP = {
        "latest": ["-create_time", "-id"],
        "resolution": ["-width", "-height", "-id"],
    }
    PICTURE_METRIC_SORT_TYPES = {"like", "comment"}

    user_dao: UserDao = Autowired()
    picture_util: PictureUtil = Autowired()
    redis_util: WebRedisUtil = Autowired()
    source_service: SourceService = Autowired()

    @classmethod
    def _resolve_picture_ordering(cls, picture_query_vo: PictureQueryVO) -> list[Any]:
        """
        根据图片查询参数解析数据库排序字段。

        :param picture_query_vo: 图片查询参数。
        :return: 数据库排序字段列表。
        """
        sort_type: Optional[str] = picture_query_vo.sort_type
        ordering = cls.PICTURE_ORDERING_MAP.get(sort_type, cls.DEFAULT_PICTURE_ORDERING)
        column_map = {
            "id": Picture.id.asc(),
            "-id": Picture.id.desc(),
            "-create_time": Picture.create_time.desc(),
            "-width": Picture.width.desc(),
            "-height": Picture.height.desc(),
        }
        return [column_map[item] for item in ordering]

    @classmethod
    def _is_picture_metric_sort(cls, sort_type: Optional[str]) -> bool:
        """
        判断图片排序类型是否需要按聚合指标排序。

        :param sort_type: 图片排序类型。
        :return: 是否需要按聚合指标排序。
        """
        return sort_type in cls.PICTURE_METRIC_SORT_TYPES

    async def list_album(self, current: int, size: int, is_user: bool = False) -> dict:
        """
        获取图库列表
        :param current:
        :param size:
        :param is_user: 是否查询某个用户
        :return:
        """
        user_id = ContextVars.token_user_id.get()
        if is_user and user_id:
            filters = [PictureAlbum.status != CheckStatusEnum.REJECT, PictureAlbum.user_id == user_id]
        else:
            filters = [PictureAlbum.album_type == AlbumTypeEnum.PUBLIC, PictureAlbum.status == CheckStatusEnum.PASS]
        offset, limit = db.page(current, size)
        total, albums = await asyncio.gather(
            db.scalar(select(func.count()).select_from(PictureAlbum).where(*filters)),
            db.model_all(
                select(PictureAlbum).where(*filters).order_by(PictureAlbum.id.desc()).offset(offset).limit(limit)
            ),
        )
        return {"total": total, "records": PictureAlbumDTO.bulk_model_validate(albums)}

    async def add_album(self, picture_album_add_vo: PictureAlbumAddVO) -> None:
        """
        添加图库分类

        :param picture_album_add_vo: 图册新增参数。
        :return: None。
        """
        user_id = ContextVars.token_user_id.get()
        picture_album = PictureAlbum(**picture_album_add_vo.model_dump(exclude_none=True))
        picture_album.user_id = user_id
        picture_album.status = CheckStatusEnum.PASS  # 目前无需审核
        if not picture_album.cover:
            picture_album.cover = await self.picture_util.get_random_img_url(only_thumb=True)
        created_album = await db.create(picture_album)
        await self.source_service.sync_owner_references(
            SourceOwnerTypeEnum.PICTURE_ALBUM,
            created_album.id,
            user_id,
            SourceService.collect_reference_urls(explicit_references={"cover": [created_album.cover]}),
        )

    async def update_album(self, picture_album_update_vo: PictureAlbumUpdateVO) -> None:
        """
        更新图库分类

        :param picture_album_update_vo: 图册更新参数。
        :return: None。
        """
        user_id = ContextVars.token_user_id.get()
        picture_album = await db.model_first(
            select(PictureAlbum).where(
                PictureAlbum.status != CheckStatusEnum.REJECT,
                PictureAlbum.id == picture_album_update_vo.id,
                PictureAlbum.user_id == user_id,
            )
        )
        if not picture_album:
            raise MyException(ErrorCode.PICTURE_ALBUM_NOT_EXIST)
        if (
            picture_album.album_type == AlbumTypeEnum.PUBLIC
            and picture_album_update_vo.album_type == AlbumTypeEnum.PRIVATE
        ):
            # 无法公开转私密
            raise MyException(ErrorCode.PICTURE_ALBUM_IS_PUBLIC)
        update_dict = picture_album_update_vo.model_dump(exclude_none=True)
        for key, value in update_dict.items():
            setattr(picture_album, key, value)
        async with db.atomic() as session:
            session.add(picture_album)
            await session.flush()
            await self.source_service.sync_owner_references(
                SourceOwnerTypeEnum.PICTURE_ALBUM,
                picture_album.id,
                user_id,
                SourceService.collect_reference_urls(explicit_references={"cover": [picture_album.cover]}),
                session=session,
            )

    async def delete_album(self, album_id: int) -> None:
        """
        删除图库分类

        :param album_id: 图册 ID。
        :return: None。
        """
        user_id = ContextVars.token_user_id.get()
        album = await db.model_first(
            select(PictureAlbum).where(
                PictureAlbum.status != CheckStatusEnum.REJECT,
                PictureAlbum.album_type == AlbumTypeEnum.PRIVATE,
                PictureAlbum.id == album_id,
                PictureAlbum.user_id == user_id,
            )
        )
        if not album:
            raise MyException(ErrorCode.PICTURE_ALBUM_NOT_EXIST)
        pictures = await db.model_all(select(Picture).where(Picture.album_id == album_id))
        picture_ids = []
        for picture in pictures:
            picture_ids.append(picture.id)
        async with db.atomic() as session:
            await self.source_service.remove_owner_references(
                SourceOwnerTypeEnum.PICTURE_ALBUM,
                album.id,
                user_id,
                session=session,
            )
            for picture_id in picture_ids:
                await self.source_service.remove_owner_references(
                    SourceOwnerTypeEnum.PICTURE,
                    picture_id,
                    user_id,
                    session=session,
                )
            await session.execute(delete(PictureAlbum).where(PictureAlbum.id == album.id))
            await session.execute(delete(Picture).where(Picture.album_id == album_id))
            await self._clear_comment(picture_ids, obj_type=ObjectTypeEnum.PICTURE, session=session)

    async def list_picture(
        self, current: int, size: int, picture_query_vo: PictureQueryVO, is_user: bool = False
    ) -> dict:
        """
        查询图片列表
        :param current:
        :param size:
        :param picture_query_vo:
        :param is_user: 是否查询某个用户
        :return:
        """
        user_id = ContextVars.token_user_id.get()
        if is_user and user_id:
            album_filters = [PictureAlbum.user_id == user_id, PictureAlbum.status == CheckStatusEnum.PASS]
        else:
            album_filters = [
                PictureAlbum.album_type == AlbumTypeEnum.PUBLIC,
                PictureAlbum.status == CheckStatusEnum.PASS,
            ]
        if picture_query_vo.album_id:
            album_filters.append(PictureAlbum.id == picture_query_vo.album_id)
        album_ids = await db.model_all(select(PictureAlbum.id).where(*album_filters))
        picture_filters = [Picture.album_id.in_(album_ids), Picture.status == CheckStatusEnum.PASS]
        if self._is_picture_metric_sort(picture_query_vo.sort_type):
            total, pictures, picture_comment_count_map = await self._list_metric_sorted_pictures(
                picture_filters, current, size, picture_query_vo.sort_type
            )
        else:
            offset, limit = db.page(current, size)
            total, pictures = await asyncio.gather(
                db.scalar(select(func.count()).select_from(Picture).where(*picture_filters)),
                db.model_all(
                    select(Picture)
                    .where(*picture_filters)
                    .order_by(*self._resolve_picture_ordering(picture_query_vo))
                    .offset(offset)
                    .limit(limit)
                ),
            )
            picture_comment_count_map = None
        records = await self._build_picture_records(pictures, user_id, picture_comment_count_map)
        return {"total": total, "records": records}

    async def _list_metric_sorted_pictures(
        self, filters: list, current: int, size: int, sort_type: str
    ) -> tuple[int, list[Picture], dict[int, int] | None]:
        """
        按点赞数或评论数对匹配图片做服务端排序并分页。

        :param filters: 图片查询条件。
        :param current: 当前页码。
        :param size: 每页数量。
        :param sort_type: 排序类型。
        :return: 总数、当前页图片列表和可复用的评论数映射。
        """
        offset, limit = db.page(current, size)
        metric_count = Picture.comment_count if sort_type == "comment" else Picture.like_count
        total, pictures = await asyncio.gather(
            db.scalar(select(func.count()).select_from(Picture).where(*filters)),
            db.model_all(
                select(Picture)
                .where(*filters)
                .order_by(metric_count.desc(), Picture.id.desc())
                .offset(offset)
                .limit(limit)
            ),
        )
        picture_comment_count_map = {picture.id: picture.comment_count for picture in pictures}
        return total, pictures, picture_comment_count_map

    async def _build_picture_records(
        self, pictures: list[Picture], user_id: int | None, picture_comment_count_map: dict[int, int] | None = None
    ) -> list[PictureDTO]:
        """
        组装图片 DTO 的用户、点赞数、评论数和登录用户点赞状态。

        :param pictures: 图片模型列表。
        :param user_id: 当前登录用户 ID。
        :param picture_comment_count_map: 可复用的图片评论数量映射。
        :return: 图片 DTO 列表。
        """
        records = PictureDTO.bulk_model_validate(pictures)
        if picture_comment_count_map is None:
            picture_comment_count_map = {picture.id: picture.comment_count for picture in records}
        for picture in records:
            picture.user = await manager.get_user_info(picture.user_id, UserBaseInfoDTO)
            picture.like_count = await self.redis_util.Picture.get_like_count(picture.id)
            picture.comment_count = picture_comment_count_map.get(picture.id, 0)
            picture.has_like = await self.redis_util.Picture.has_like(user_id, picture.id)
        return records

    async def add_picture(self, picture_add_vo: PictureAddVO) -> None:
        """
        添加图片

        :param picture_add_vo: 图片新增参数。
        :return: None。
        """
        is_exists = await db.scalar(
            select(func.count())
            .select_from(PictureAlbum)
            .where(PictureAlbum.id == picture_add_vo.album_id, PictureAlbum.status == CheckStatusEnum.PASS)
        )
        if not is_exists:
            raise MyException(ErrorCode.PICTURE_ALBUM_NOT_EXIST)
        user_id = ContextVars.token_user_id.get()
        picture = Picture(**picture_add_vo.model_dump(exclude_none=True))
        picture.user_id = user_id
        picture.status = CheckStatusEnum.PASS  # 目前默认无需审核
        if not picture.thumb_url:
            picture.thumb_url = picture.url
        created_picture = await db.create(picture)
        await self.source_service.sync_owner_references(
            SourceOwnerTypeEnum.PICTURE,
            created_picture.id,
            user_id,
            SourceService.collect_reference_urls(
                explicit_references={"original": [created_picture.url], "thumbnail": [created_picture.thumb_url]}
            ),
        )

    async def update_picture(self, picture_update_vo: PictureUpdateVO) -> None:
        """
        更新图片信息

        :param picture_update_vo: 图片更新参数。
        :return: None。
        """
        user_id = ContextVars.token_user_id.get()
        if picture_update_vo.album_id:
            is_exists = await db.scalar(
                select(func.count())
                .select_from(PictureAlbum)
                .where(
                    PictureAlbum.id == picture_update_vo.album_id,
                    PictureAlbum.user_id == user_id,
                    PictureAlbum.status == CheckStatusEnum.PASS,
                )
            )
            if not is_exists:
                raise MyException(ErrorCode.PICTURE_ALBUM_NOT_EXIST)
        if picture_update_vo.url and not (
            picture_update_vo.width or picture_update_vo.height or picture_update_vo.size
        ):
            raise MyException(ErrorCode.PARAM_ERROR)
        picture = await db.model_first(
            select(Picture).where(
                Picture.status != CheckStatusEnum.REJECT, Picture.id == picture_update_vo.id, Picture.user_id == user_id
            )
        )
        if not picture:
            raise MyException(ErrorCode.PICTURE_NOT_EXIST)
        update_dict = picture_update_vo.model_dump(exclude_none=True, exclude={"id"})
        if "url" in update_dict and not update_dict.get("thumb_url"):
            update_dict["thumb_url"] = update_dict["url"]
        for key, value in update_dict.items():
            setattr(picture, key, value)
        async with db.atomic() as session:
            session.add(picture)
            await session.flush()
            await self.source_service.sync_owner_references(
                SourceOwnerTypeEnum.PICTURE,
                picture.id,
                user_id,
                SourceService.collect_reference_urls(
                    explicit_references={"original": [picture.url], "thumbnail": [picture.thumb_url]}
                ),
                session=session,
            )

    async def delete_picture(self, batch_vo: BatchVO) -> None:
        """
        删除图片

        :param batch_vo: 批量图片 ID。
        :return: None。
        """
        user_id = ContextVars.token_user_id.get()
        filters = [Picture.status != CheckStatusEnum.CHECKING, Picture.id.in_(batch_vo.ids), Picture.user_id == user_id]
        pictures = await db.model_all(select(Picture).where(*filters))
        picture_ids = []
        for picture in pictures:
            picture_ids.append(picture.id)
        async with db.atomic() as session:
            for picture_id in picture_ids:
                await self.source_service.remove_owner_references(
                    SourceOwnerTypeEnum.PICTURE,
                    picture_id,
                    user_id,
                    session=session,
                )
            await session.execute(delete(Picture).where(*filters))
            await self._clear_comment(picture_ids, obj_type=ObjectTypeEnum.PICTURE, session=session)

    async def _clear_comment(
        self, obj_ids: list[int], obj_type: ObjectTypeEnum, session: AsyncSession | None = None
    ) -> None:
        """
        清除对象相关评论。

        :param obj_ids: 对象 ID 列表。
        :param obj_type: 对象类型。
        :param session: 可复用的数据库会话。
        :return: None。
        """
        if not obj_ids:
            return
        stmt = delete(Comment).where(Comment.obj_id.in_(obj_ids), Comment.obj_type == obj_type)
        if session:
            await session.execute(stmt)
        else:
            await db.execute(stmt)
