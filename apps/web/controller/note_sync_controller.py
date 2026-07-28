from fastapi import APIRouter, Response

from apps.base.core.depend_inject import Autowired, Controller
from apps.base.utils.response_util import ResponseUtil
from apps.web.service.note_sync_service import NoteSyncService
from apps.web.vo.note_sync_vo import NoteSyncPushVO

router = APIRouter(tags=["私人笔记同步"])


@Controller(router)
class NoteSyncController:
    """桌面端私人笔记同步接口。"""

    note_sync_service: NoteSyncService = Autowired()

    @router.get("/note-sync/snapshot", summary="获取私人笔记同步快照")
    async def snapshot(self) -> Response:
        """
        获取当前用户的完整私人笔记同步快照。

        :return: 包含同步快照的统一成功响应。
        """
        return ResponseUtil.success(await self.note_sync_service.snapshot())

    @router.post("/note-sync/push", summary="推送私人笔记本地变更")
    async def push(self, push_vo: NoteSyncPushVO) -> Response:
        """
        幂等合并桌面端本地变更并返回最新快照。

        :param push_vo: 桌面端批量同步数据。
        :return: 包含合并结果的统一成功响应。
        """
        return ResponseUtil.success(await self.note_sync_service.push(push_vo))
