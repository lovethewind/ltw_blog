import argparse
import asyncio
import json
import re
from dataclasses import asdict, dataclass

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from apps.base.core.sqlalchemy.session import close_sqlalchemy_engine, sqlalchemy_session
from apps.base.enum.oss import DirType
from apps.base.enum.source import SourceOwnerTypeEnum, SourceStatusEnum
from apps.base.models.article import Article
from apps.base.models.note import Note, NoteHistory
from apps.base.models.picture import Picture, PictureAlbum
from apps.base.models.source import Source
from apps.base.models.user import User
from apps.base.utils.source_reference_util import SourceReferenceUtil
from apps.web.config.server_config import init_container_config
from apps.base.service.source_service import SourceService


@dataclass(frozen=True)
class OwnerResources:
    """单个业务对象当前持有的资源集合。"""

    owner_type: SourceOwnerTypeEnum
    owner_id: int
    user_id: int
    references: dict[str, set[str]]


@dataclass
class BackfillReport:
    """历史资源引用回填统计。"""

    owners: int = 0
    urls: int = 0
    matched_urls: int = 0
    created_sources: int = 0
    missing_sources: int = 0
    ignored_urls: int = 0


def parse_args() -> argparse.Namespace:
    """
    解析历史资源回填命令参数。

    :return: 命令参数。
    """
    parser = argparse.ArgumentParser(description="审计并回填历史资源引用")
    parser.add_argument(
        "--execute",
        action="store_true",
        help="实际写入 object_key 和资源引用；默认只读审计",
    )
    return parser.parse_args()


def infer_source_type(object_key: str) -> str | None:
    """
    根据 OSS 对象路径推断资源类型。

    :param object_key: OSS 对象路径。
    :return: 资源类型；不是项目生成的对象路径时返回 None。
    """
    parts = object_key.split("/")
    source_types = {item.name.lower() for item in DirType}
    if (
        len(parts) >= 4
        and parts[0] == "media"
        and parts[1].lower() in source_types
        and re.fullmatch(r"\d{8}", parts[2])
        and re.search(r"(?i)[0-9a-f]{32}", parts[-1])
    ):
        return parts[1].lower()
    return None


def article_resources(article: Article) -> OwnerResources:
    """
    汇总文章资源。

    :param article: 文章模型。
    :return: 文章资源集合。
    """
    attachment_urls = {
        str(item.get("url") or "").strip()
        for item in (article.attach_list or [])
        if isinstance(item, dict) and item.get("url")
    }
    return OwnerResources(
        owner_type=SourceOwnerTypeEnum.ARTICLE,
        owner_id=article.id,
        user_id=article.user_id,
        references=SourceService.collect_reference_urls(
            content=article.content,
            explicit_references={
                "cover": [article.cover, article.cover_thumb],
                "attachment": attachment_urls,
            },
        ),
    )


def note_resources(note: Note) -> OwnerResources:
    """
    汇总笔记资源。

    :param note: 笔记模型。
    :return: 笔记资源集合。
    """
    return OwnerResources(
        owner_type=SourceOwnerTypeEnum.NOTE,
        owner_id=note.id,
        user_id=note.user_id,
        references=SourceService.collect_reference_urls(content=note.content),
    )


def note_history_resources(history: NoteHistory) -> OwnerResources:
    """
    汇总笔记历史版本资源。

    :param history: 笔记历史版本。
    :return: 历史版本资源集合。
    """
    return OwnerResources(
        owner_type=SourceOwnerTypeEnum.NOTE_HISTORY,
        owner_id=history.id,
        user_id=history.user_id,
        references=SourceService.collect_reference_urls(content=history.content),
    )


def user_resources(user: User) -> OwnerResources:
    """
    汇总用户头像和背景资源。

    :param user: 用户模型。
    :return: 用户资料资源集合。
    """
    return OwnerResources(
        owner_type=SourceOwnerTypeEnum.USER_PROFILE,
        owner_id=user.id,
        user_id=user.id,
        references=SourceService.collect_reference_urls(
            explicit_references={
                "avatar": [user.avatar],
                "background": [user.background],
            }
        ),
    )


def picture_resources(picture: Picture) -> OwnerResources:
    """
    汇总图库图片资源。

    :param picture: 图库图片。
    :return: 图库图片资源集合。
    """
    return OwnerResources(
        owner_type=SourceOwnerTypeEnum.PICTURE,
        owner_id=picture.id,
        user_id=picture.user_id,
        references=SourceService.collect_reference_urls(
            explicit_references={
                "original": [picture.url],
                "thumbnail": [picture.thumb_url],
            }
        ),
    )


def picture_album_resources(album: PictureAlbum) -> OwnerResources:
    """
    汇总图册封面资源。

    :param album: 图册模型。
    :return: 图册资源集合。
    """
    return OwnerResources(
        owner_type=SourceOwnerTypeEnum.PICTURE_ALBUM,
        owner_id=album.id,
        user_id=album.user_id,
        references=SourceService.collect_reference_urls(explicit_references={"cover": [album.cover]}),
    )


async def load_owner_resources(session: AsyncSession) -> list[OwnerResources]:
    """
    查询全部需要保留的业务资源。

    :param session: 数据库会话。
    :return: 业务资源集合。
    """
    articles = list((await session.execute(select(Article).where(Article.is_deleted.is_(False)))).scalars().all())
    notes = list((await session.execute(select(Note))).scalars().all())
    histories = list((await session.execute(select(NoteHistory))).scalars().all())
    users = list((await session.execute(select(User))).scalars().all())
    pictures = list((await session.execute(select(Picture))).scalars().all())
    albums = list((await session.execute(select(PictureAlbum))).scalars().all())
    return [
        *(article_resources(item) for item in articles),
        *(note_resources(item) for item in notes),
        *(note_history_resources(item) for item in histories),
        *(user_resources(item) for item in users),
        *(picture_resources(item) for item in pictures),
        *(picture_album_resources(item) for item in albums),
    ]


async def ensure_sources(
    session: AsyncSession,
    owner: OwnerResources,
    sources: list[Source],
    execute: bool,
    report: BackfillReport,
) -> None:
    """
    匹配历史 URL，并在执行模式下补建缺失的站内资源。

    :param session: 数据库会话。
    :param owner: 业务资源集合。
    :param sources: 当前用户的资源记录。
    :param execute: 是否实际写入。
    :param report: 回填统计。
    :return: None。
    """
    urls = set().union(*owner.references.values()) if owner.references else set()
    report.urls += len(urls)
    if not urls:
        return
    by_url = {source.url: source for source in sources}
    by_object_key = {
        object_key: source
        for source in sources
        if (object_key := source.object_key or SourceReferenceUtil.object_key(source.url))
    }
    if execute:
        for object_key, source in by_object_key.items():
            if not source.object_key:
                source.object_key = object_key
    for url in urls:
        object_key = SourceReferenceUtil.object_key(url)
        source = by_url.get(url) or (by_object_key.get(object_key) if object_key else None)
        if source is not None:
            report.matched_urls += 1
            if execute and object_key and not source.object_key:
                source.object_key = object_key
            continue
        source_type = infer_source_type(object_key) if object_key else None
        if not object_key or source_type is None:
            report.ignored_urls += 1
            continue
        report.missing_sources += 1
        if not execute:
            continue
        source = Source(
            user_id=owner.user_id,
            url=url,
            object_key=object_key,
            source_type=source_type,
            status=SourceStatusEnum.ACTIVE,
            is_deleted=False,
        )
        session.add(source)
        await session.flush()
        sources.append(source)
        by_url[url] = source
        by_object_key[object_key] = source
        report.created_sources += 1
    if execute:
        await session.flush()


async def backfill(session: AsyncSession, execute: bool) -> BackfillReport:
    """
    审计并按需回填全部历史资源引用。

    :param session: 数据库会话。
    :param execute: 是否实际写入。
    :return: 回填统计。
    """
    owners = await load_owner_resources(session)
    report = BackfillReport(owners=len(owners))
    source_service = SourceService()
    source_map: dict[int, list[Source]] = {}
    for source in list((await session.execute(select(Source))).scalars().all()):
        source_map.setdefault(source.user_id, []).append(source)
    for owner in owners:
        await ensure_sources(
            session,
            owner,
            source_map.setdefault(owner.user_id, []),
            execute,
            report,
        )
        if execute:
            await source_service.sync_owner_references(
                owner.owner_type,
                owner.owner_id,
                owner.user_id,
                owner.references,
                session=session,
            )
    if execute:
        await session.commit()
    return report


async def run(execute: bool) -> BackfillReport:
    """
    初始化数据库环境并运行历史资源回填。

    :param execute: 是否实际写入。
    :return: 回填统计。
    """
    init_container_config()
    try:
        async with sqlalchemy_session() as session:
            return await backfill(session, execute)
    finally:
        await close_sqlalchemy_engine()


def main() -> int:
    """
    执行历史资源审计命令。

    :return: 进程退出码。
    """
    args = parse_args()
    report = asyncio.run(run(args.execute))
    print(json.dumps(asdict(report), ensure_ascii=False, indent=2))
    if not args.execute:
        print("当前为只读审计；确认报告后使用 --execute 才会写入数据库。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
