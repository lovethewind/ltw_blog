from datetime import datetime
from typing import Any

from sqlalchemy import delete, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from apps.base.core.depend_inject import Autowired, Component
from apps.base.core.sqlalchemy.db_helper import db
from apps.base.enum.error_code import ErrorCode
from apps.base.enum.source import SourceOwnerTypeEnum
from apps.base.exception.my_exception import MyException
from apps.base.models.note import Note, NoteFolder, NoteHistory, NoteTag, NoteTagRelation
from apps.base.service.source_service import SourceService
from apps.web.core.context_vars import ContextVars
from apps.web.vo.note_sync_vo import (
    NoteSyncFolderVO,
    NoteSyncHistoryVO,
    NoteSyncNoteVO,
    NoteSyncPushVO,
    NoteSyncTagVO,
    NoteSyncTombstoneVO,
)


@Component()
class NoteSyncService:
    """处理桌面端私人笔记的幂等同步。"""

    source_service: SourceService = Autowired()

    async def snapshot(self) -> dict[str, list[dict[str, Any]]]:
        """
        获取当前用户可同步的完整笔记快照。

        :return: 文件夹、标签和笔记快照。
        """
        user_id = ContextVars.token_user_id.get()
        async with db.session() as session:
            return await self._snapshot_with_session(session, user_id)

    async def push(self, push_vo: NoteSyncPushVO) -> dict[str, Any]:
        """
        推送桌面端本地变更并返回合并后的完整快照。

        :param push_vo: 桌面端批量变更。
        :return: 合并快照、实体映射和冲突笔记客户端 ID。
        """
        user_id = ContextVars.token_user_id.get()
        mappings: list[dict[str, Any]] = []
        conflict_client_ids: list[str] = []
        async with db.atomic() as session:
            # 必须先同步文件夹和标签，再同步笔记：笔记使用 client_id 引用它们，
            # 这样桌面端新建的一整组本地数据可以在一次请求中完成服务端 ID 映射。
            folder_map = await self._upsert_folders(session, user_id, push_vo.folders, mappings)
            tag_map = await self._upsert_tags(session, user_id, push_vo.tags, mappings)
            note_map = await self._upsert_notes(
                session,
                user_id,
                push_vo.notes,
                folder_map,
                tag_map,
                mappings,
                conflict_client_ids,
            )
            await self._upsert_histories(
                session,
                user_id,
                push_vo.histories,
                note_map,
                folder_map,
                tag_map,
            )
            # 墓碑最后处理，避免同一批次中被提升的子文件夹或笔记在引用尚未解析时丢失。
            await self._apply_tombstones(session, user_id, push_vo.tombstones)
        # 写事务提交后重新查询完整快照，桌面端据此统一收敛本地状态，
        # 同时也能拉取其他设备或网页端在本次同步前写入的内容。
        return {
            "snapshot": await self.snapshot(),
            "mappings": mappings,
            "conflictClientIds": conflict_client_ids,
        }

    async def _snapshot_with_session(self, session: AsyncSession, user_id: int) -> dict[str, list[dict[str, Any]]]:
        """
        使用指定会话构建同步快照。

        :param session: 数据库会话。
        :param user_id: 当前用户 ID。
        :return: 同步快照。
        """
        folders = (
            (
                await session.execute(
                    select(NoteFolder)
                    .where(NoteFolder.user_id == user_id)
                    .order_by(NoteFolder.sort_order, NoteFolder.id)
                )
            )
            .scalars()
            .all()
        )
        tags = (
            (
                await session.execute(
                    select(NoteTag).where(NoteTag.user_id == user_id).order_by(NoteTag.name, NoteTag.id)
                )
            )
            .scalars()
            .all()
        )
        notes = (
            (await session.execute(select(Note).where(Note.user_id == user_id).order_by(Note.update_time, Note.id)))
            .scalars()
            .all()
        )
        # 对外关系统一使用 client_id，而不是 64 位数据库主键。
        # client_id 在桌面端是 UUID 字符串，既能避免 JavaScript 精度问题，
        # 也允许尚未上传的新文件夹、标签和笔记提前建立关联。
        folder_client_ids = {folder.id: folder.client_id for folder in folders}
        tag_client_ids = {tag.id: tag.client_id for tag in tags}
        relation_rows = (
            await session.execute(
                select(NoteTagRelation.note_id, NoteTagRelation.tag_id)
                .join(Note, Note.id == NoteTagRelation.note_id)
                .where(Note.user_id == user_id)
            )
        ).all()
        note_tag_map: dict[int, list[str]] = {}
        for note_id, tag_id in relation_rows:
            client_id = tag_client_ids.get(tag_id)
            if client_id:
                note_tag_map.setdefault(note_id, []).append(client_id)
        histories = (
            (
                await session.execute(
                    select(NoteHistory)
                    .where(NoteHistory.user_id == user_id)
                    .order_by(NoteHistory.note_id, NoteHistory.create_time.desc(), NoteHistory.id.desc())
                )
            )
            .scalars()
            .all()
        )
        history_counts: dict[int, int] = {}
        synced_histories: list[NoteHistory] = []
        for history in histories:
            history_counts[history.note_id] = history_counts.get(history.note_id, 0) + 1
            if history_counts[history.note_id] <= 50:
                synced_histories.append(history)
        note_client_ids = {note.id: note.client_id for note in notes}
        tag_names = {tag.id: tag.name for tag in tags}
        return {
            "folders": [
                {
                    "clientId": folder.client_id,
                    "serverId": folder.id,
                    "parentClientId": folder_client_ids.get(folder.parent_id),
                    "name": folder.name,
                    "sortOrder": folder.sort_order,
                    "isDeleted": folder.is_deleted,
                    "deletedTime": folder.deleted_time,
                    "deletedRootClientId": folder_client_ids.get(folder.deleted_root_id),
                    "createdAt": folder.create_time,
                    "updatedAt": folder.update_time,
                }
                for folder in folders
            ],
            "tags": [
                {
                    "clientId": tag.client_id,
                    "serverId": tag.id,
                    "name": tag.name,
                    "createdAt": tag.create_time,
                    "updatedAt": tag.update_time,
                }
                for tag in tags
            ],
            "notes": [
                {
                    "clientId": note.client_id,
                    "serverId": note.id,
                    "folderClientId": folder_client_ids.get(note.folder_id),
                    "title": note.title,
                    "content": note.content,
                    "isPinned": note.is_pinned,
                    "isDeleted": note.is_deleted,
                    "deletedTime": note.deleted_time,
                    "deletedByFolderClientId": folder_client_ids.get(note.deleted_by_folder_id),
                    "tagClientIds": note_tag_map.get(note.id, []),
                    "createdAt": note.create_time,
                    "updatedAt": note.update_time,
                }
                for note in notes
            ],
            "histories": [
                {
                    "clientId": history.client_id,
                    "noteClientId": note_client_ids.get(history.note_id),
                    "title": history.title,
                    "content": history.content,
                    "folderClientId": folder_client_ids.get(history.folder_id),
                    "tagNames": [tag_names[tag_id] for tag_id in history.tag_ids if tag_id in tag_names],
                    "createdAt": history.create_time,
                }
                for history in synced_histories
                if history.note_id in note_client_ids
            ],
        }

    async def _upsert_folders(
        self,
        session: AsyncSession,
        user_id: int,
        folders: list[NoteSyncFolderVO],
        mappings: list[dict[str, Any]],
    ) -> dict[str, NoteFolder]:
        """
        按父子顺序写入文件夹。

        :param session: 数据库会话。
        :param user_id: 当前用户 ID。
        :param folders: 待同步文件夹。
        :param mappings: 实体映射结果容器。
        :return: 客户端 ID 到文件夹模型的映射。
        """
        existing = (await session.execute(select(NoteFolder).where(NoteFolder.user_id == user_id))).scalars().all()
        by_client = {folder.client_id: folder for folder in existing}
        by_server = {folder.id: folder for folder in existing}
        pending = list(folders)
        # 文件夹可能以任意顺序到达。这里采用拓扑式循环：
        # 只有父文件夹已经能映射时才处理子文件夹，直到本批次全部解析完成。
        while pending:
            progressed = False
            for item in pending[:]:
                parent = by_client.get(item.parent_client_id) if item.parent_client_id else None
                if item.parent_client_id and parent is None:
                    continue
                # 已同步实体优先使用 server_id 精确定位；首次上传则使用 client_id 幂等定位。
                # 名称匹配用于合并网页端已经存在的同级文件夹，避免唯一索引冲突。
                folder = by_server.get(item.server_id) if item.server_id else by_client.get(item.client_id)
                if folder is None:
                    folder = next(
                        (
                            current
                            for current in existing
                            if current.parent_id == (parent.id if parent else None) and current.name == item.name
                        ),
                        None,
                    )
                if folder is None:
                    folder = NoteFolder(user_id=user_id, client_id=item.client_id)
                    session.add(folder)
                    existing.append(folder)
                folder.parent_id = parent.id if parent else None
                folder.name = item.name.strip()
                folder.sort_order = item.sort_order
                folder.is_deleted = item.is_deleted
                folder.deleted_time = item.deleted_time if item.is_deleted else None
                await session.flush()
                by_client[item.client_id] = folder
                by_server[folder.id] = folder
                mappings.append(self._mapping("folder", item.client_id, folder))
                pending.remove(item)
                progressed = True
            if not progressed:
                # 无法继续通常表示父 client_id 缺失或出现循环引用，整批回滚比写入残缺树更安全。
                raise MyException(ErrorCode.PARAM_ERROR)
        for item in folders:
            folder = by_client[item.client_id]
            deleted_root = by_client.get(item.deleted_root_client_id)
            folder.deleted_root_id = deleted_root.id if item.is_deleted and deleted_root else None
        await session.flush()
        return by_client

    async def _upsert_tags(
        self,
        session: AsyncSession,
        user_id: int,
        tags: list[NoteSyncTagVO],
        mappings: list[dict[str, Any]],
    ) -> dict[str, NoteTag]:
        """
        幂等写入标签。

        :param session: 数据库会话。
        :param user_id: 当前用户 ID。
        :param tags: 待同步标签。
        :param mappings: 实体映射结果容器。
        :return: 客户端 ID 到标签模型的映射。
        """
        existing = (await session.execute(select(NoteTag).where(NoteTag.user_id == user_id))).scalars().all()
        by_client = {tag.client_id: tag for tag in existing}
        by_server = {tag.id: tag for tag in existing}
        for item in tags:
            # server_id/client_id 保证重试幂等；名称兜底用于复用网页端同名标签。
            tag = by_server.get(item.server_id) if item.server_id else by_client.get(item.client_id)
            if tag is None:
                tag = next((current for current in existing if current.name == item.name.strip()), None)
            if tag is None:
                tag = NoteTag(user_id=user_id, client_id=item.client_id, name=item.name.strip())
                session.add(tag)
                existing.append(tag)
            else:
                tag.name = item.name.strip()
            await session.flush()
            by_client[item.client_id] = tag
            by_server[tag.id] = tag
            mappings.append(self._mapping("tag", item.client_id, tag))
        return by_client

    async def _upsert_notes(
        self,
        session: AsyncSession,
        user_id: int,
        notes: list[NoteSyncNoteVO],
        folder_map: dict[str, NoteFolder],
        tag_map: dict[str, NoteTag],
        mappings: list[dict[str, Any]],
        conflict_client_ids: list[str],
    ) -> dict[str, Note]:
        """
        写入笔记并检测正文并发冲突。

        :param session: 数据库会话。
        :param user_id: 当前用户 ID。
        :param notes: 待同步笔记。
        :param folder_map: 文件夹客户端 ID 映射。
        :param tag_map: 标签客户端 ID 映射。
        :param mappings: 实体映射结果容器。
        :param conflict_client_ids: 冲突客户端 ID 容器。
        :return: 客户端 ID 到笔记模型的映射。
        """
        existing = (await session.execute(select(Note).where(Note.user_id == user_id))).scalars().all()
        by_client = {note.client_id: note for note in existing}
        by_server = {note.id: note for note in existing}
        for item in notes:
            note = by_server.get(item.server_id) if item.server_id else by_client.get(item.client_id)
            # base_update_time 是桌面端最后一次看到的云端版本。
            # 若云端随后又被网页或其他设备修改，本次不覆盖云端，只返回冲突标记；
            # 桌面端会把未上传版本另存为“冲突副本”，从而保留双方内容。
            if note is not None and self._is_conflict(item.base_update_time, note.update_time):
                conflict_client_ids.append(item.client_id)
                mappings.append(self._mapping("note", item.client_id, note))
                continue
            if note is None:
                note = Note(user_id=user_id, client_id=item.client_id)
                session.add(note)
            note.folder_id = folder_map[item.folder_client_id].id if item.folder_client_id in folder_map else None
            note.title = item.title.strip() or "无标题笔记"
            note.content = item.content
            note.is_pinned = item.is_pinned
            note.is_deleted = item.is_deleted
            note.deleted_time = item.deleted_time if item.is_deleted else None
            deleted_by_folder = folder_map.get(item.deleted_by_folder_client_id)
            note.deleted_by_folder_id = deleted_by_folder.id if item.is_deleted and deleted_by_folder else None
            await session.flush()
            await self.source_service.sync_owner_references(
                SourceOwnerTypeEnum.NOTE,
                note.id,
                user_id,
                SourceService.collect_reference_urls(content=note.content),
                session=session,
            )
            # 标签关系按完整集合覆盖，保证删除标签关系也能同步，而不是只能追加。
            await session.execute(delete(NoteTagRelation).where(NoteTagRelation.note_id == note.id))
            for tag_client_id in dict.fromkeys(item.tag_client_ids):
                tag = tag_map.get(tag_client_id)
                if tag:
                    session.add(NoteTagRelation(note_id=note.id, tag_id=tag.id))
            await session.flush()
            mappings.append(self._mapping("note", item.client_id, note))
            by_client[item.client_id] = note
            by_server[note.id] = note
        return by_client

    async def _upsert_histories(
        self,
        session: AsyncSession,
        user_id: int,
        histories: list[NoteSyncHistoryVO],
        note_map: dict[str, Note],
        folder_map: dict[str, NoteFolder],
        tag_map: dict[str, NoteTag],
    ) -> None:
        """
        幂等写入桌面端历史版本并按笔记保留最新 50 条。

        :param session: 数据库会话。
        :param user_id: 当前用户 ID。
        :param histories: 待同步历史版本。
        :param note_map: 笔记客户端 ID 映射。
        :param folder_map: 文件夹客户端 ID 映射。
        :param tag_map: 标签客户端 ID 映射。
        :return: None。
        """
        existing = (await session.execute(select(NoteHistory).where(NoteHistory.user_id == user_id))).scalars().all()
        by_client = {history.client_id: history for history in existing}
        tags_by_name = {tag.name: tag for tag in tag_map.values()}
        affected_note_ids: set[int] = set()
        affected_histories: list[NoteHistory] = []
        for item in histories:
            note = note_map.get(item.note_client_id)
            if note is None:
                continue
            history = by_client.get(item.client_id)
            if history is None:
                history = NoteHistory(user_id=user_id, client_id=item.client_id)
                session.add(history)
                by_client[item.client_id] = history
            history.note_id = note.id
            history.title = item.title.strip() or "无标题笔记"
            history.content = item.content
            folder = folder_map.get(item.folder_client_id)
            history.folder_id = folder.id if folder else None
            history.tag_ids = [tags_by_name[name].id for name in dict.fromkeys(item.tag_names) if name in tags_by_name]
            history.create_time = (
                item.created_at.astimezone().replace(tzinfo=None) if item.created_at.tzinfo else item.created_at
            )
            affected_note_ids.add(note.id)
            affected_histories.append(history)
        await session.flush()
        for history in affected_histories:
            await self.source_service.sync_owner_references(
                SourceOwnerTypeEnum.NOTE_HISTORY,
                history.id,
                user_id,
                SourceService.collect_reference_urls(content=history.content),
                session=session,
            )
        for note_id in affected_note_ids:
            old_ids = (
                await session.scalars(
                    select(NoteHistory.id)
                    .where(NoteHistory.note_id == note_id, NoteHistory.user_id == user_id)
                    .order_by(NoteHistory.create_time.desc(), NoteHistory.id.desc())
                    .offset(50)
                )
            ).all()
            if old_ids:
                for history_id in old_ids:
                    await self.source_service.remove_owner_references(
                        SourceOwnerTypeEnum.NOTE_HISTORY,
                        history_id,
                        user_id,
                        session=session,
                    )
                await session.execute(delete(NoteHistory).where(NoteHistory.id.in_(old_ids)))

    async def _apply_tombstones(
        self,
        session: AsyncSession,
        user_id: int,
        tombstones: list[NoteSyncTombstoneVO],
    ) -> None:
        """
        应用桌面端永久删除墓碑。

        :param session: 数据库会话。
        :param user_id: 当前用户 ID。
        :param tombstones: 待应用墓碑。
        :return: None。
        """
        for item in tombstones:
            if item.entity_type == "note":
                # 永久删除笔记时同步清理标签关系和云端历史版本。
                note = await self._find_note(session, user_id, item)
                if note:
                    history_ids = list(
                        (
                            await session.execute(
                                select(NoteHistory.id).where(
                                    NoteHistory.note_id == note.id,
                                    NoteHistory.user_id == user_id,
                                )
                            )
                        )
                        .scalars()
                        .all()
                    )
                    await self.source_service.remove_owner_references(
                        SourceOwnerTypeEnum.NOTE,
                        note.id,
                        user_id,
                        session=session,
                    )
                    for history_id in history_ids:
                        await self.source_service.remove_owner_references(
                            SourceOwnerTypeEnum.NOTE_HISTORY,
                            history_id,
                            user_id,
                            session=session,
                        )
                    await session.execute(delete(NoteTagRelation).where(NoteTagRelation.note_id == note.id))
                    await session.execute(delete(NoteHistory).where(NoteHistory.note_id == note.id))
                    await session.delete(note)
            elif item.entity_type == "history":
                filters = [NoteHistory.user_id == user_id]
                filters.append(
                    NoteHistory.id == item.server_id if item.server_id else NoteHistory.client_id == item.client_id
                )
                history = await session.scalar(select(NoteHistory).where(*filters))
                if history:
                    await self.source_service.remove_owner_references(
                        SourceOwnerTypeEnum.NOTE_HISTORY,
                        history.id,
                        user_id,
                        session=session,
                    )
                    await session.delete(history)
            elif item.entity_type == "tag":
                # 标签删除只解除关系，不删除任何笔记。
                tag = await self._find_tag(session, user_id, item)
                if tag:
                    await session.execute(delete(NoteTagRelation).where(NoteTagRelation.tag_id == tag.id))
                    await session.delete(tag)
            else:
                # 桌面端删除文件夹采用“内容提升一级”的语义：
                # 子文件夹和直属笔记先移动到父级，再删除目标文件夹本身。
                folder = await self._find_folder(session, user_id, item)
                if folder:
                    await session.execute(
                        update(NoteFolder)
                        .where(NoteFolder.user_id == user_id, NoteFolder.parent_id == folder.id)
                        .values(parent_id=folder.parent_id)
                    )
                    await session.execute(
                        update(Note)
                        .where(Note.user_id == user_id, Note.folder_id == folder.id)
                        .values(folder_id=folder.parent_id)
                    )
                    await session.delete(folder)

    async def _find_note(self, session: AsyncSession, user_id: int, item: NoteSyncTombstoneVO) -> Note | None:
        """
        按服务端或客户端 ID 查找笔记。

        :param session: 数据库会话。
        :param user_id: 当前用户 ID。
        :param item: 删除墓碑。
        :return: 匹配的笔记。
        """
        filters = [Note.user_id == user_id]
        filters.append(Note.id == item.server_id if item.server_id else Note.client_id == item.client_id)
        return await session.scalar(select(Note).where(*filters))

    async def _find_tag(self, session: AsyncSession, user_id: int, item: NoteSyncTombstoneVO) -> NoteTag | None:
        """
        按服务端或客户端 ID 查找标签。

        :param session: 数据库会话。
        :param user_id: 当前用户 ID。
        :param item: 删除墓碑。
        :return: 匹配的标签。
        """
        filters = [NoteTag.user_id == user_id]
        filters.append(NoteTag.id == item.server_id if item.server_id else NoteTag.client_id == item.client_id)
        return await session.scalar(select(NoteTag).where(*filters))

    async def _find_folder(self, session: AsyncSession, user_id: int, item: NoteSyncTombstoneVO) -> NoteFolder | None:
        """
        按服务端或客户端 ID 查找文件夹。

        :param session: 数据库会话。
        :param user_id: 当前用户 ID。
        :param item: 删除墓碑。
        :return: 匹配的文件夹。
        """
        filters = [NoteFolder.user_id == user_id]
        filters.append(NoteFolder.id == item.server_id if item.server_id else NoteFolder.client_id == item.client_id)
        return await session.scalar(select(NoteFolder).where(*filters))

    @staticmethod
    def _is_conflict(base_update_time: datetime | None, server_update_time: datetime) -> bool:
        """
        判断桌面端编辑基线是否落后于云端。

        :param base_update_time: 桌面端最后一次获取的云端更新时间。
        :param server_update_time: 当前云端更新时间。
        :return: 是否存在并发冲突。
        """
        if base_update_time is None:
            # 首次上传没有云端基线，不可能与既有云端版本形成时间冲突。
            return False
        left = base_update_time.replace(tzinfo=None)
        right = server_update_time.replace(tzinfo=None)
        # 统一响应中的时间精度为秒，允许 1 秒内的序列化截断误差。
        return abs((left - right).total_seconds()) > 1

    @staticmethod
    def _mapping(entity_type: str, client_id: str, entity: Any) -> dict[str, Any]:
        """
        构造本地实体到云端实体的映射。

        :param entity_type: 实体类型。
        :param client_id: 本地客户端 ID。
        :param entity: 云端模型。
        :return: 实体映射。
        """
        # serverId 由 ResponseUtil 在 JSON 编码前转换为十进制字符串，
        # Electron/SQLite 全程按字符串保存，避免 JavaScript Number 的 53 位精度上限。
        return {
            "entityType": entity_type,
            "clientId": client_id,
            "serverId": entity.id,
            "canonicalClientId": entity.client_id,
            "updatedAt": entity.update_time,
        }
