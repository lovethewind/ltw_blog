from redis.asyncio import Redis
from sqlalchemy import func, select

from apps.base.constant.redis_constant import RedisConstant
from apps.base.core.depend_inject import logger
from apps.base.core.sqlalchemy.db_helper import db
from apps.base.enum.action import ActionTypeEnum, ObjectTypeEnum
from apps.base.models.action import Action, ActionCount
from apps.base.models.user import User
from apps.base.utils.action_count_util import mark_action_count_dirty


class UserMethod:
    """
    用户相关方法
    """

    EMPTY_MEMBER = "__empty__"
    DESKTOP_AUTH_KEY_PREFIX = "user:desktop_auth"

    def __init__(self, redis: Redis):
        self._redis = redis

    async def gen_uid(self):
        """
        生成用户uid
        :return:
        """
        key = f"{RedisConstant.USER_UID_GENERATOR_KEY}"
        if not await self._redis.exists(key):
            stmt = select(func.max(User.uid))
            value = await db.scalar(stmt) or 0
            value = max(value, 10000)
            logger.info(f"init uid cache:{value}")
            await self._redis.set(key, value)
        return await self._redis.incr(key)

    async def add_view_count(self, user_id: int) -> int:
        """
        增加用户访问量
        :param user_id: 用户id
        :return: 新浏览次数
        """
        ret = await self._redis.hincrby(RedisConstant.USER_VIEW_COUNT_MAP_KEY, str(user_id))
        await mark_action_count_dirty(
            self._redis,
            RedisConstant.USER_VIEW_COUNT_MAP_KEY,
            ObjectTypeEnum.USER,
            ActionTypeEnum.VIEW,
            user_id,
        )
        return ret

    async def get_view_count(self, user_id: int) -> int:
        """
        获取用户访问量。

        :param user_id: 用户 ID。
        :return: 用户访问量。
        """
        key = str(user_id)
        ret = await self._redis.hget(RedisConstant.USER_VIEW_COUNT_MAP_KEY, key)
        if ret is None:
            ret = (
                await db.scalar(
                    select(ActionCount.count).where(
                        ActionCount.obj_id == user_id,
                        ActionCount.obj_type == ObjectTypeEnum.USER,
                        ActionCount.action_type == ActionTypeEnum.VIEW,
                    )
                )
                or 0
            )
            await self._redis.hset(RedisConstant.USER_VIEW_COUNT_MAP_KEY, key, str(ret))
        return int(ret)

    async def get_user_error_count(self, user_id: int):
        key = f"{RedisConstant.USER_ERROR_COUNT_KEY}:{user_id}"
        ret = await self._redis.get(key) or 0
        return int(ret)

    async def incr_user_error_count(self, user_id: int, ex: int = 60 * 30):
        """
        增加用户错误次数
        :param user_id: 用户id
        :param ex: 过期时间
        :return: 新错误次数
        """
        key = f"{RedisConstant.USER_ERROR_COUNT_KEY}:{user_id}"
        if not await self._redis.exists(key):
            await self._redis.set(key, 0, ex=ex)
        ret = await self._redis.incr(key)
        return ret

    async def delete_user_error_count(self, user_id: int):
        """
        删除用户错误次数
        :param user_id: 用户id
        """
        key = f"{RedisConstant.USER_ERROR_COUNT_KEY}:{user_id}"
        await self._redis.delete(key)

    async def add_unlock_key(self, key: str, value: int):
        """
        存储解除封禁限制的key
        :param key:
        :param value:
        :return:
        """
        key = f"{RedisConstant.USER_UNBLOCK_KEY}:{key}"
        await self._redis.set(key, value=value, ex=30 * 60)

    async def get_unlock_key(self, key: str) -> list[int] | None:
        """
        检查解除封禁限制的key
        :param key:
        :return:
        """
        key = f"{RedisConstant.USER_UNBLOCK_KEY}:{key}"
        ret = await self._redis.get(key)
        if ret:
            return [int(item) for item in ret.split(":")]

    async def delete_unlock_key(self, key: str):
        """
        删除解除封禁限制的key
        :param key:
        :return:
        """
        key = f"{RedisConstant.USER_UNBLOCK_KEY}:{key}"
        await self._redis.delete(key)

    async def save_desktop_auth_code(self, state: str, code: str, user_id: int, ex: int = 120) -> None:
        """
        保存短期有效的桌面端浏览器登录授权码。

        :param state: 桌面端生成的随机状态值。
        :param code: 服务端生成的一次性授权码。
        :param user_id: 已登录用户 ID。
        :param ex: 授权码有效秒数。
        :return: None。
        """
        key = f"{self.DESKTOP_AUTH_KEY_PREFIX}:{state}:{code}"
        await self._redis.set(key, str(user_id), ex=ex)

    async def consume_desktop_auth_code(self, state: str, code: str) -> int | None:
        """
        原子读取并删除桌面端浏览器登录授权码。

        :param state: 桌面端生成的随机状态值。
        :param code: 服务端生成的一次性授权码。
        :return: 授权用户 ID；授权码无效或已使用时返回 None。
        """
        key = f"{self.DESKTOP_AUTH_KEY_PREFIX}:{state}:{code}"
        script = """
        local value = redis.call('GET', KEYS[1])
        if not value then
            return false
        end
        redis.call('DEL', KEYS[1])
        return value
        """
        value = await self._redis.eval(script, 1, key)
        return int(value) if value is not None else None

    async def get_user_collect_articles(self, user_id: int) -> list[int]:
        """
        获取用户收藏的文章集合

        :param user_id: 用户id。
        :return: 文章id集合。
        """
        key = f"{RedisConstant.USER_COLLECT_ARTICLE_ZSET_KEY}:{user_id}"
        if not await self._redis.exists(key):
            stmt = select(Action.obj_id, Action.create_time).where(
                Action.user_id == user_id,
                Action.obj_type == ObjectTypeEnum.ARTICLE,
                Action.action_type == ActionTypeEnum.COLLECT,
                Action.status.is_(True),
            )
            collects = await db.all(stmt)
            collects_map = {collect.obj_id: collect.create_time.timestamp() for collect in collects}
            await self._redis.zadd(key, {self.EMPTY_MEMBER: 0, **collects_map})
        ret = await self._redis.zrange(key, 0, -1)
        ret = [int(article_id) for article_id in ret if article_id != self.EMPTY_MEMBER]
        return ret

    async def is_collect_article(self, user_id: int, article_id: int) -> bool:
        """
        用户是否已收藏该文章
        :param user_id:
        :param article_id:
        :return:
        """
        key = f"{RedisConstant.USER_COLLECT_ARTICLE_ZSET_KEY}:{user_id}"
        if not await self._redis.exists(key):
            await self.get_user_collect_articles(user_id)
        ret = await self._redis.zscore(key, article_id)
        return ret is not None

    async def get_user_like_articles(self, user_id: int) -> list[int]:
        """
        获取用户点赞的文章集合

        :param user_id: 用户id。
        :return: 文章id集合。
        """
        key = f"{RedisConstant.USER_LIKE_ARTICLE_ZSET_KEY}:{user_id}"
        if not await self._redis.exists(key):
            stmt = select(Action.obj_id, Action.create_time).where(
                Action.user_id == user_id,
                Action.obj_type == ObjectTypeEnum.ARTICLE,
                Action.action_type == ActionTypeEnum.LIKE,
                Action.status.is_(True),
            )
            likes = await db.all(stmt)
            likes_map = {like.obj_id: like.create_time.timestamp() for like in likes}
            await self._redis.zadd(key, {self.EMPTY_MEMBER: 0, **likes_map})
        ret = await self._redis.zrange(key, 0, -1)
        ret = [int(article_id) for article_id in ret if article_id != self.EMPTY_MEMBER]
        return ret

    async def has_like_article(self, user_id: int, article_id: int) -> bool:
        """
        用户是否已点赞该文章
        :param user_id:
        :param article_id:
        :return:
        """
        key = f"{RedisConstant.USER_LIKE_ARTICLE_ZSET_KEY}:{user_id}"
        if not await self._redis.exists(key):
            await self.get_user_like_articles(user_id)
        ret = await self._redis.zscore(key, article_id)
        return ret is not None

    async def get_user_like_comments(self, user_id: int) -> list[int]:
        """
        获取用户点赞的评论集合

        :param user_id: 用户id。
        :return: 评论id集合。
        """
        key = f"{RedisConstant.USER_LIKE_COMMENT_ZSET_KEY}:{user_id}"
        if not await self._redis.exists(key):
            stmt = select(Action.obj_id, Action.create_time).where(
                Action.user_id == user_id,
                Action.obj_type == ObjectTypeEnum.COMMENT,
                Action.action_type == ActionTypeEnum.LIKE,
                Action.status.is_(True),
            )
            likes = await db.all(stmt)
            likes_map = {like.obj_id: like.create_time.timestamp() for like in likes}
            await self._redis.zadd(key, {self.EMPTY_MEMBER: 0, **likes_map})
        ret = await self._redis.zrange(key, 0, -1)
        ret = [int(comment_id) for comment_id in ret if comment_id != self.EMPTY_MEMBER]
        return ret

    async def has_like_comment(self, user_id: int, comment_id: int) -> bool:
        """
        用户是否已点赞该评论
        :param user_id:
        :param comment_id:
        :return:
        """
        key = f"{RedisConstant.USER_LIKE_COMMENT_ZSET_KEY}:{user_id}"
        if not await self._redis.exists(key):
            await self.get_user_like_comments(user_id)
        ret = await self._redis.zscore(key, comment_id)
        return ret is not None
