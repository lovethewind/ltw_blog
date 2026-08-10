from datetime import datetime, timedelta
from typing import Iterable, Mapping

from sqlalchemy import delete, or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from apps.base.core.depend_inject import Component
from apps.base.core.sqlalchemy.db_helper import db
from apps.base.enum.source import SourceOwnerTypeEnum, SourceStatusEnum
from apps.base.models.source import Source, SourceReference
from apps.base.utils.source_reference_util import SourceReferenceUtil


@Component()
class SourceService:
    """统一维护资源状态和业务引用关系。"""

    DELETE_GRACE_PERIOD = timedelta(days=7)

    @classmethod
    def collect_reference_urls(
        cls,
        content: str | None = None,
        explicit_references: Mapping[str, Iterable[str | None]] | None = None,
    ) -> dict[str, set[str]]:
        """
        汇总正文和明确业务字段中的资源地址。

        :param content: Markdown 或 HTML 正文。
        :param explicit_references: 引用类型到资源 URL 的映射。
        :return: 引用类型到规范化 URL 集合的映射。
        """
        references: dict[str, set[str]] = {}
        content_urls = SourceReferenceUtil.extract_urls(content)
        if content_urls:
            references["content"] = content_urls
        for reference_type, urls in (explicit_references or {}).items():
            normalized_urls = cls._normalize_urls(urls)
            if normalized_urls:
                references[reference_type] = normalized_urls
        return references

    async def create_pending_source(
        self,
        user_id: int,
        url: str,
        source_type: str,
        session: AsyncSession | None = None,
    ) -> Source:
        """
        记录一次已签发上传地址对应的待确认资源。

        :param user_id: 资源所属用户 ID。
        :param url: 资源访问地址。
        :param source_type: 资源目录类型。
        :param session: 可复用的数据库会话。
        :return: 待确认资源记录。
        """
        if session is None:
            async with db.atomic() as atomic_session:
                return await self.create_pending_source(user_id, url, source_type, session=atomic_session)

        source = Source(
            user_id=user_id,
            url=url,
            object_key=SourceReferenceUtil.object_key(url),
            source_type=source_type,
            status=SourceStatusEnum.PENDING,
        )
        session.add(source)
        await session.flush()
        return source

    async def sync_owner_references(
        self,
        owner_type: SourceOwnerTypeEnum,
        owner_id: int,
        user_id: int,
        references: Mapping[str, Iterable[str | None]],
        session: AsyncSession | None = None,
    ) -> None:
        """
        将业务对象的资源引用同步为当前完整集合。

        同步只维护引用和待删除状态，不在业务事务中物理删除 OSS 文件。

        :param owner_type: 业务对象类型。
        :param owner_id: 业务对象 ID。
        :param user_id: 资源所属用户 ID。
        :param references: 引用类型到资源 URL 的映射。
        :param session: 可复用的数据库会话。
        :return: None。
        """
        if session is None:
            async with db.atomic() as atomic_session:
                await self.sync_owner_references(
                    owner_type,
                    owner_id,
                    user_id,
                    references,
                    session=atomic_session,
                )
            return

        reference_urls = {reference_type: self._normalize_urls(urls) for reference_type, urls in references.items()}
        all_urls = set().union(*reference_urls.values()) if reference_urls else set()
        object_keys = {
            object_key for url in all_urls if (object_key := SourceReferenceUtil.object_key(url)) is not None
        }
        sources: list[Source] = []
        if all_urls or object_keys:
            source_filters = [Source.url.in_(all_urls)] if all_urls else []
            if object_keys:
                source_filters.append(Source.object_key.in_(object_keys))
            sources = list(
                (
                    await session.execute(
                        select(Source).where(Source.user_id == user_id, or_(*source_filters)).order_by(Source.id)
                    )
                )
                .scalars()
                .all()
            )

        sources_by_url = {source.url: source for source in sources}
        sources_by_object_key: dict[str, Source] = {}
        for source in sources:
            if source.object_key:
                sources_by_object_key.setdefault(source.object_key, source)

        desired_references: set[tuple[int, str]] = set()
        for reference_type, urls in reference_urls.items():
            for url in urls:
                source = sources_by_url.get(url)
                if source is None:
                    object_key = SourceReferenceUtil.object_key(url)
                    source = sources_by_object_key.get(object_key) if object_key else None
                if source is not None:
                    desired_references.add((source.id, reference_type))

        existing_references = list(
            (
                await session.execute(
                    select(SourceReference).where(
                        SourceReference.owner_type == owner_type,
                        SourceReference.owner_id == owner_id,
                    )
                )
            )
            .scalars()
            .all()
        )
        existing_keys = {(reference.source_id, reference.reference_type) for reference in existing_references}
        added_keys = desired_references - existing_keys
        removed_keys = existing_keys - desired_references
        for source_id, reference_type in added_keys:
            session.add(
                SourceReference(
                    source_id=source_id,
                    owner_type=owner_type,
                    owner_id=owner_id,
                    reference_type=reference_type,
                )
            )
        if removed_keys:
            for source_id, reference_type in removed_keys:
                await session.execute(
                    delete(SourceReference).where(
                        SourceReference.owner_type == owner_type,
                        SourceReference.owner_id == owner_id,
                        SourceReference.source_id == source_id,
                        SourceReference.reference_type == reference_type,
                    )
                )

        active_source_ids = {item[0] for item in desired_references}
        if active_source_ids:
            await session.execute(
                update(Source)
                .where(Source.id.in_(active_source_ids), Source.user_id == user_id)
                .values(status=SourceStatusEnum.ACTIVE, is_deleted=False, delete_after=None)
            )
        await session.flush()

        removed_source_ids = {item[0] for item in removed_keys} - active_source_ids
        if removed_source_ids:
            referenced_source_ids = set(
                (
                    await session.execute(
                        select(SourceReference.source_id)
                        .where(SourceReference.source_id.in_(removed_source_ids))
                        .distinct()
                    )
                )
                .scalars()
                .all()
            )
            unreferenced_source_ids = removed_source_ids - referenced_source_ids
            if unreferenced_source_ids:
                await session.execute(
                    update(Source)
                    .where(Source.id.in_(unreferenced_source_ids), Source.user_id == user_id)
                    .values(
                        status=SourceStatusEnum.PENDING_DELETE,
                        is_deleted=True,
                        delete_after=datetime.now() + self.DELETE_GRACE_PERIOD,
                    )
                )

    async def remove_owner_references(
        self,
        owner_type: SourceOwnerTypeEnum,
        owner_id: int,
        user_id: int,
        session: AsyncSession | None = None,
    ) -> None:
        """
        解除指定业务对象的全部资源引用。

        :param owner_type: 业务对象类型。
        :param owner_id: 业务对象 ID。
        :param user_id: 资源所属用户 ID。
        :param session: 可复用的数据库会话。
        :return: None。
        """
        await self.sync_owner_references(owner_type, owner_id, user_id, {}, session=session)

    @staticmethod
    def _normalize_urls(urls: str | Iterable[str | None]) -> set[str]:
        """
        将单个 URL 或 URL 集合规范化为去重集合。

        :param urls: 单个 URL 或 URL 可迭代对象。
        :return: 去除空值后的 URL 集合。
        """
        candidates: Iterable[str | None] = (urls,) if isinstance(urls, str) else urls
        return {normalized_url for url in candidates if (normalized_url := str(url or "").strip())}
