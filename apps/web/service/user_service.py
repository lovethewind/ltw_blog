import asyncio
import datetime
import logging

from sqlalchemy import func, or_, select, update
from sqlalchemy.exc import IntegrityError
from starlette.requests import Request

from apps.base.constant.email_constant import EmailConstant
from apps.base.core.depend_inject import Autowired, Component, RefreshScope, Value
from apps.base.core.sqlalchemy.db_helper import db
from apps.base.enum.article import ArticleStatusEnum
from apps.base.enum.comment import CommentStatusEnum
from apps.base.enum.common import VerifyCodeTypeEnum
from apps.base.enum.error_code import ErrorCode
from apps.base.enum.notice import NoticeTypeEnum
from apps.base.enum.source import SourceOwnerTypeEnum
from apps.base.enum.user import GenderEnum, UserRestrictionTypeEnum, WechatCodeTypeEnum
from apps.base.exception.my_exception import MyException
from apps.base.models.article import Article
from apps.base.models.comment import Comment
from apps.base.models.user import User, UserRestriction, UserSettings
from apps.base.utils.desensitized_util import DesensitizedUtil
from apps.base.utils.encrypt_util import EncryptUtil
from apps.base.utils.ip_util import IpUtil
from apps.base.utils.picture_util import PictureUtil
from apps.base.utils.random_util import RandomUtil
from apps.base.utils.wechat_util import WechatUtil
from apps.web.core.context_vars import ContextVars
from apps.web.core.kafka.util import KafkaUtil
from apps.web.dao.chat_dao import ChatDao
from apps.web.dao.user_dao import UserDao
from apps.web.dto.chat_dto import WSMessageDTO
from apps.web.dto.notice_dto import NoticeSaveDTO
from apps.web.dto.user_dto import (
    CachedUserInfoDTO,
    CachedUserRestrictionDTO,
    UserBaseInfoDTO,
    UserCommonInfoDTO,
    UserInfoDTO,
    UserSettingsType,
    WechatScanResultDTO,
    WechatScanResultEnum,
)
from apps.base.service.source_service import SourceService
from apps.web.utils.redis_util import WebRedisUtil
from apps.web.utils.redis_util.wechat import WechatScanUpdateResult
from apps.web.utils.token_util import TokenUtil
from apps.web.utils.ws_util import manager
from apps.web.vo.user_vo import (
    AddUserViewCountVO,
    ChangeEmailBindVO,
    ChangeMobileBindVO,
    ChangePasswordTypeEnum,
    ChangePasswordVO,
    DesktopAuthCodeVO,
    DesktopAuthExchangeVO,
    ForgetPasswordVO,
    LoginVO,
    RegisterVO,
    UserUpdateVO,
    WechatAppletRegisterVO,
    WechatBindParamsVO,
)

logger = logging.getLogger(__name__)


@Component()
@RefreshScope("app.web")
class UserService:
    user_dao: UserDao = Autowired()
    chat_dao: ChatDao = Autowired()
    redis_util: WebRedisUtil = Autowired()
    wechat_util: WechatUtil = Autowired()
    picture_util: PictureUtil = Autowired()
    kafka_util: KafkaUtil = Autowired()
    source_service: SourceService = Autowired()
    MAX_ERROR_TIMES: str = Value("app.web.max-error-login-times")
    UNBLOCK_LOGIN_URL: str = Value("app.web.unblock-login-url")

    async def login(self, login_vo: LoginVO) -> dict[str, str]:
        """
        多种方式登录。

        :param login_vo: 登录参数。
        :return: 登录令牌。
        """
        request = ContextVars.request.get()
        stmt = select(User)
        if login_vo.username:
            stmt = stmt.where(User.username == login_vo.username)
        elif login_vo.email:
            stmt = stmt.where(User.email == login_vo.email)
        elif login_vo.mobile:
            stmt = stmt.where(User.mobile == login_vo.mobile)
        else:
            raise MyException(ErrorCode.PARAM_ERROR)
        user = await db.model_first(stmt)
        if not user:
            raise MyException(ErrorCode.ACCOUNT_NOT_EXIST)
        error_count = await self.redis_util.User.get_user_error_count(user.id)
        if error_count >= self.MAX_ERROR_TIMES:
            raise MyException(ErrorCode.ACCOUNT_IS_FORBIDDEN)
        if login_vo.password:
            # 密码登录
            if not EncryptUtil.equals(login_vo.password, user.password):
                error_count = await self.redis_util.User.incr_user_error_count(user.id)
                if error_count >= self.MAX_ERROR_TIMES:  # 登录错误次数超过10次
                    if user.email:
                        # 给绑定的邮件发送解封邮件
                        random_code = RandomUtil.uuid4()
                        unblock_url = self.UNBLOCK_LOGIN_URL.format(random_code)
                        # 禁止登录
                        now = datetime.datetime.now()
                        end_time = now + datetime.timedelta(minutes=30)
                        async with db.atomic() as session:
                            user_restrict = UserRestriction(
                                user_id=user.id,
                                restrict_type=UserRestrictionTypeEnum.BAN,
                                start_time=now,
                                end_time=end_time,
                            )
                            session.add(user_restrict)
                            await session.flush()
                            key = f"{user_restrict.id}:{user.id}"
                            await self.redis_util.User.add_unlock_key(random_code, key)
                            await self.kafka_util.send_email(
                                user.email,
                                EmailConstant.RESET_ERROR_LOGIN_TITLE,
                                EmailConstant.RESET_ERROR_LOGIN_CONTENT.format(
                                    end_time.strftime("%Y-%m-%d %H:%M:%S"), unblock_url
                                ),
                            )
                    raise MyException(ErrorCode.ACCOUNT_IS_FORBIDDEN)
                raise MyException(ErrorCode.PASSWORD_ERROR)
        elif not await self.redis_util.VerifyCode.check_verify_code(
            login_vo.mobile, login_vo.code, VerifyCodeTypeEnum.LOGIN
        ):
            # 验证码登录
            raise MyException(ErrorCode.CODE_VERIFY_ERROR)
        user_restriction_dto = await self._check_user_restriction(user)
        if user_restriction_dto.user_forbidden:
            raise MyException(ErrorCode.ACCOUNT_IS_FORBIDDEN)
        user.last_login_ip = IpUtil.get_ip_address(request)
        user.address = IpUtil.get_address_from_request(request)
        user.last_login_time = datetime.datetime.now()
        update_stmt = (
            update(User)
            .where(User.id == user.id)
            .values(
                last_login_ip=user.last_login_ip,
                address=user.address,
                last_login_time=user.last_login_time,
            )
        )
        await asyncio.gather(
            self.redis_util.User.delete_user_error_count(user.id),
            db.execute(update_stmt),
        )
        token = TokenUtil.create_token(user.id, user.username)
        return {"token": token}

    async def create_desktop_auth_code(self, auth_vo: DesktopAuthCodeVO) -> dict[str, str]:
        """
        为当前已登录用户签发短期一次性桌面端授权码。

        :param auth_vo: 桌面端授权状态参数。
        :return: 一次性授权码与原状态值。
        """
        user_id = ContextVars.token_user_id.get()
        code = RandomUtil.uuid4().replace("-", "")
        await self.redis_util.User.save_desktop_auth_code(auth_vo.state, code, user_id)
        return {"code": code, "state": auth_vo.state}

    async def exchange_desktop_auth_code(self, auth_vo: DesktopAuthExchangeVO) -> dict[str, str]:
        """
        消费一次性授权码并为桌面端签发登录令牌。

        :param auth_vo: 桌面端授权码兑换参数。
        :return: 桌面端登录令牌。
        """
        user_id = await self.redis_util.User.consume_desktop_auth_code(auth_vo.state, auth_vo.code)
        if user_id is None:
            raise MyException(ErrorCode.TOKEN_IS_INVALID)
        user = await db.model_first(select(User).where(User.id == user_id))
        if not user:
            raise MyException(ErrorCode.ACCOUNT_NOT_EXIST)
        user_restriction_dto = await self._check_user_restriction(user)
        if user_restriction_dto.user_forbidden:
            raise MyException(ErrorCode.ACCOUNT_IS_FORBIDDEN)
        return {"token": TokenUtil.create_token(user.id, user.username)}

    @staticmethod
    async def _check_user_restriction(user: User) -> CachedUserRestrictionDTO:
        """
        获取用户当前生效的限制。

        :param user: 用户对象。
        :return: 用户限制状态。
        """
        user_info = await manager.get_user_info(user.id, CachedUserInfoDTO)
        return user_info.user_restrictions.resolve(datetime.datetime.now())

    async def info(self) -> UserInfoDTO:
        """
        获取自身用户信息。

        :return: 用户信息。
        """
        user_id = ContextVars.token_user_id.get()
        user = await db.model_first(select(User).where(User.id == user_id))
        if not user:
            raise MyException(ErrorCode.ACCOUNT_NOT_EXIST)
        user.user_restrictions = CachedUserRestrictionDTO()
        dto = UserInfoDTO.model_validate(user, from_attributes=True)
        dto.email = DesensitizedUtil.email(dto.email)
        dto.mobile = DesensitizedUtil.mobile_phone(dto.mobile)
        dto.wechat = DesensitizedUtil.password(dto.wechat)
        (
            dto.article_collect_set,
            dto.article_like_set,
            dto.comment_like_set,
            dto.user_restrictions,
            dto.user_settings,
        ) = await asyncio.gather(
            self.redis_util.User.get_user_collect_articles(user_id),
            self.redis_util.User.get_user_like_articles(user_id),
            self.redis_util.User.get_user_like_comments(user_id),
            self._check_user_restriction(user),
            self.user_dao.get_user_settings(user_id),
        )
        return dto

    async def unblock(self, key: str) -> None:
        """
        根据解封密钥解除用户登录限制。

        :param key: 解封密钥。
        :return: None。
        """
        value = await self.redis_util.User.get_unlock_key(key)
        if not value:
            return
        restrict_id, user_id = value
        await asyncio.gather(
            self.redis_util.User.delete_user_error_count(user_id),
            db.execute(
                update(UserRestriction)
                .where(UserRestriction.id == restrict_id)
                .values(
                    is_cancel=True,
                    cancel_time=datetime.datetime.now(),
                    cancel_reason="用户点击邮件链接解封",
                )
            ),
        )
        await self.redis_util.User.delete_unlock_key(key)

    async def _fill_register_base_info(self, user: User, request: Request, register_vo: RegisterVO) -> None:
        """
        填充用户注册基础信息。

        :param user: 待注册用户。
        :param request: 当前注册请求。
        :param register_vo: 用户注册参数。
        :return: None。
        """

        user.username = register_vo.username
        user.nickname = register_vo.nickname
        user.password = EncryptUtil.encrypt(register_vo.password)
        user.last_login_ip = IpUtil.get_ip_address(request)
        user.address = IpUtil.get_address_from_request(request)
        user.summary = "这个人很懒，什么都没有留下"
        user.uid, user.avatar, user.background = await asyncio.gather(
            self.redis_util.User.gen_uid(),
            self.picture_util.get_random_avatar_url(only_thumb=True),
            self.picture_util.get_random_img_url(),
        )
        user.gender = GenderEnum.SECRET

    async def email_register(self, register_vo: RegisterVO) -> dict[str, str]:
        """
        用户邮箱注册。

        :param register_vo: 注册参数。
        :return: 登录令牌。
        """
        request = ContextVars.request.get()
        if not register_vo.email or not register_vo.code:
            raise MyException(ErrorCode.PARAM_ERROR)
        if not await self.redis_util.VerifyCode.check_verify_code(
            register_vo.email, register_vo.code, VerifyCodeTypeEnum.REGISTER
        ):
            raise MyException(ErrorCode.CODE_VERIFY_ERROR)
        user = User()
        user.email = register_vo.email
        await self._fill_register_base_info(user, request, register_vo)
        async with db.atomic() as session:
            exist_user_id = await session.scalar(
                select(User.id).where(
                    or_(
                        User.username == register_vo.username,
                        User.email == register_vo.email,
                    )
                )
            )
            if exist_user_id is not None:
                raise MyException(ErrorCode.ACCOUNT_HAS_EXIST)
            session.add(user)
            await session.flush()
        await self.redis_util.VerifyCode.delete_verify_code(register_vo.email, VerifyCodeTypeEnum.REGISTER)
        asyncio.create_task(self._send_notice(user))
        token = TokenUtil.create_token(user.id, user.username)
        return {"token": token}

    async def mobile_register(self, register_vo: RegisterVO) -> dict[str, str]:
        """
        用户手机号注册。

        :param register_vo: 注册参数。
        :return: 登录令牌。
        """
        request = ContextVars.request.get()
        if not register_vo.mobile or not register_vo.code:
            raise MyException(ErrorCode.PARAM_ERROR)
        if not await self.redis_util.VerifyCode.check_verify_code(
            register_vo.mobile, register_vo.code, VerifyCodeTypeEnum.REGISTER
        ):
            raise MyException(ErrorCode.CODE_VERIFY_ERROR)
        user = User()
        user.mobile = register_vo.mobile
        await self._fill_register_base_info(user, request, register_vo)
        async with db.atomic() as session:
            exist_user_id = await session.scalar(
                select(User.id).where(
                    or_(
                        User.username == register_vo.username,
                        User.mobile == register_vo.mobile,
                    )
                )
            )
            if exist_user_id is not None:
                raise MyException(ErrorCode.ACCOUNT_HAS_EXIST)
            session.add(user)
            await session.flush()
        await self.redis_util.VerifyCode.delete_verify_code(register_vo.mobile, VerifyCodeTypeEnum.REGISTER)
        asyncio.create_task(self._send_notice(user))
        token = TokenUtil.create_token(user.id, user.username)
        return {"token": token}

    async def get_user_info_by_uid(self, uid: int) -> UserCommonInfoDTO:
        """
        根据 UID 获取用户信息。

        :param uid: 用户 UID。
        :return: 用户公开信息。
        """
        login_user_id = ContextVars.token_user_id.get()
        user = await db.model_first(select(User).where(User.uid == uid))
        if not user:
            raise MyException(ErrorCode.ACCOUNT_NOT_EXIST)
        dto = UserCommonInfoDTO.model_validate(user, from_attributes=True)
        (
            dto.is_friend,
            dto.is_blocked,
        ) = await asyncio.gather(
            self.chat_dao.is_friend(login_user_id, user.id),
            self.chat_dao.is_blocked(login_user_id, user.id),
        )
        return dto

    async def get_user_info(self, user_id: int) -> UserCommonInfoDTO:
        """
        根据用户 ID 获取公开信息。

        :param user_id: 用户 ID。
        :return: 用户公开信息。
        """
        login_user_id = ContextVars.token_user_id.get()
        user = await db.model_first(select(User).where(User.id == user_id))
        if not user:
            raise MyException(ErrorCode.ACCOUNT_NOT_EXIST)
        user_id = user.id
        dto = UserCommonInfoDTO.model_validate(user, from_attributes=True)
        (
            dto.comment_count,
            dto.article_count,
            my_article_ids,
            dto.view_count,
            dto.is_followed,
            dto.is_my_fans,
            dto.fans_count,
            dto.is_friend,
            dto.is_blocked,
            dto.user_settings,
        ) = await asyncio.gather(
            db.scalar(
                select(func.count(Comment.id)).where(
                    Comment.user_id == user_id,
                    Comment.status == CommentStatusEnum.PASS,
                )
            ),
            db.scalar(
                select(func.count(Article.id)).where(
                    Article.user_id == user_id,
                    Article.status == ArticleStatusEnum.PUBLISHED,
                    Article.is_deleted.is_(False),
                )
            ),
            db.model_all(
                select(Article.id).where(
                    Article.user_id == user_id,
                    Article.is_deleted.is_(False),
                )
            ),
            self.redis_util.User.get_view_count(user_id),
            self.redis_util.Action.is_followed(login_user_id, user_id),
            self.redis_util.Action.is_fans(login_user_id, user_id),
            self.redis_util.Action.get_fans_count(user_id),
            self.chat_dao.is_friend(login_user_id, user_id),
            self.chat_dao.is_blocked(login_user_id, user_id),
            self.user_dao.get_user_common_settings(user_id),
        )
        dto.article_view_count, dto.article_comment_count, dto.article_like_me_count, dto.article_collect_count = (
            await asyncio.gather(
                self.redis_util.Article.get_articles_view_count(my_article_ids),
                self.redis_util.Article.get_articles_comment_count(my_article_ids),
                self.redis_util.Article.get_articles_like_count(my_article_ids),
                self.redis_util.Article.get_articles_collect_count(my_article_ids),
            )
        )
        return dto

    async def add_view_count(self, add_user_view_count_vo: AddUserViewCountVO):
        """
        增加用户访问量
        :param add_user_view_count_vo:
        :return:
        """
        await self.redis_util.User.add_view_count(add_user_view_count_vo.user_id)

    async def change_password_by_find(self, forget_password_vo: ForgetPasswordVO) -> None:
        """
        通过找回密码修改密码。

        :param forget_password_vo: 找回密码参数。
        :return: None。
        """
        if forget_password_vo.email:
            key = "email"
            value = forget_password_vo.email
            check = forget_password_vo.email
        elif forget_password_vo.mobile:
            key = "mobile"
            value = forget_password_vo.mobile
            check = forget_password_vo.mobile
        else:
            raise MyException(ErrorCode.PARAM_ERROR)
        if not await self.redis_util.VerifyCode.check_verify_code(
            check, forget_password_vo.code, VerifyCodeTypeEnum.FIND_PASSWORD
        ):
            raise MyException(ErrorCode.CODE_VERIFY_ERROR)
        await db.execute(
            update(User)
            .where(getattr(User, key) == value)
            .values(password=EncryptUtil.encrypt(forget_password_vo.password))
        )
        await self.redis_util.VerifyCode.delete_verify_code(check, VerifyCodeTypeEnum.FIND_PASSWORD)

    async def change_password_by_login(self, change_password_vo: ChangePasswordVO) -> None:
        """
        通过登录修改密码。

        :param change_password_vo: 修改密码参数。
        :return: None。
        """
        user_id = ContextVars.token_user_id.get()
        user = await db.model_first(select(User).where(User.id == user_id))
        if not user:
            raise MyException(ErrorCode.ACCOUNT_NOT_EXIST)
        match change_password_vo.change_type:
            case ChangePasswordTypeEnum.OLD_PASSWORD:
                if not EncryptUtil.equals(change_password_vo.old_password, user.password):
                    raise MyException(ErrorCode.PASSWORD_ERROR)
            case ChangePasswordTypeEnum.EMAIL_CODE:
                if not await self.redis_util.VerifyCode.check_verify_code(
                    user.email, change_password_vo.code, VerifyCodeTypeEnum.CHANGE_PASSWORD
                ):
                    raise MyException(ErrorCode.CODE_VERIFY_ERROR)
                await self.redis_util.VerifyCode.delete_verify_code(user.email, VerifyCodeTypeEnum.CHANGE_PASSWORD)
            case ChangePasswordTypeEnum.MOBILE_CODE:
                if not await self.redis_util.VerifyCode.check_verify_code(
                    user.mobile, change_password_vo.code, VerifyCodeTypeEnum.CHANGE_PASSWORD
                ):
                    raise MyException(ErrorCode.CODE_VERIFY_ERROR)
                await self.redis_util.VerifyCode.delete_verify_code(user.mobile, VerifyCodeTypeEnum.CHANGE_PASSWORD)
            case ChangePasswordTypeEnum.WECHAT_SCAN:
                context = await self.redis_util.Wechat.get_random_code_context(change_password_vo.random_code)
                if (
                    not context
                    or context.code_type != WechatCodeTypeEnum.CHANGE_PASSWORD
                    or context.user_id != user_id
                    or user.wechat != context.open_id
                ):
                    raise MyException(ErrorCode.WECHAT_NOT_SCAN)
                await self.redis_util.Wechat.delete_random_code_openid(change_password_vo.random_code)
        await db.execute(
            update(User).where(User.id == user_id).values(password=EncryptUtil.encrypt(change_password_vo.password))
        )

    async def update_user_info(self, user_update_vo: UserUpdateVO) -> None:
        """
        更新用户信息并刷新 Redis 资料缓存。

        :param user_update_vo: 用户资料更新参数
        :return: None
        """
        user_id = ContextVars.token_user_id.get()
        update_data = user_update_vo.model_dump(exclude_none=True)
        if {"avatar", "background"} & update_data.keys():
            user = await db.model_first(select(User).where(User.id == user_id))
            if not user:
                raise MyException(ErrorCode.ACCOUNT_NOT_EXIST)
            avatar = update_data.get("avatar", user.avatar)
            background = update_data.get("background", user.background)
            async with db.atomic() as session:
                await session.execute(update(User).where(User.id == user_id).values(**update_data))
                await self.source_service.sync_owner_references(
                    SourceOwnerTypeEnum.USER_PROFILE,
                    user_id,
                    user_id,
                    SourceService.collect_reference_urls(
                        explicit_references={
                            "avatar": [avatar],
                            "background": [background],
                        }
                    ),
                    session=session,
                )
        else:
            await db.execute(update(User).where(User.id == user_id).values(**update_data))
        try:
            await manager.update_user_info(user_id)
        except Exception as e:
            logger.exception(f"用户[{user_id}]Redis 资料缓存更新失败 {e}")

    async def save_user_settings(self, user_settings: UserSettingsType) -> None:
        """
        保存用户设置。

        :param user_settings: 用户设置。
        :return: None。
        """
        user_id = ContextVars.token_user_id.get()
        async with db.atomic() as session:
            result = await session.execute(
                select(UserSettings).where(
                    UserSettings.user_id == user_id,
                    UserSettings.setting_key.in_(user_settings.keys()),
                )
            )
            db_user_settings = result.scalars().all()
            db_user_settings_dict = {item.setting_key: item for item in db_user_settings}
            save_items = []
            for key, value in user_settings.items():
                setting_value = str(value)
                item = db_user_settings_dict.get(key)
                if item is None:
                    save_items.append(
                        UserSettings(
                            user_id=user_id,
                            setting_key=key,
                            setting_value=setting_value,
                        )
                    )
                elif item.setting_value != setting_value:
                    item.setting_value = setting_value
            if save_items:
                session.add_all(save_items)

    async def change_email_bind(self, change_email_bind_vo: ChangeEmailBindVO) -> None:
        """
        修改邮箱绑定。

        :param change_email_bind_vo: 邮箱换绑参数。
        :return: None。
        """
        user_id = ContextVars.token_user_id.get()
        exist_user_id, user = await asyncio.gather(
            db.scalar(select(User.id).where(User.email == change_email_bind_vo.email)),
            db.model_first(select(User).where(User.id == user_id)),
        )
        if exist_user_id is not None:
            raise MyException(ErrorCode.EMAIL_HAS_EXISTS)
        if not user:
            raise MyException(ErrorCode.ACCOUNT_NOT_EXIST)
        old_email = user.email
        # 验证旧邮箱验证码
        if old_email and not await self.redis_util.VerifyCode.check_verify_code(
            old_email, change_email_bind_vo.old_code, VerifyCodeTypeEnum.CHANGE_BIND
        ):
            raise MyException(ErrorCode.CODE_VERIFY_ERROR)
        # 验证新邮箱验证码
        if not await self.redis_util.VerifyCode.check_verify_code(
            change_email_bind_vo.email, change_email_bind_vo.code, VerifyCodeTypeEnum.CHANGE_BIND
        ):
            raise MyException(ErrorCode.CODE_VERIFY_ERROR)
        try:
            await db.execute(update(User).where(User.id == user_id).values(email=change_email_bind_vo.email))
        except IntegrityError as e:
            raise MyException(ErrorCode.EMAIL_HAS_EXISTS) from e
        clear_tasks = [
            self.redis_util.VerifyCode.delete_verify_code(
                change_email_bind_vo.email,
                VerifyCodeTypeEnum.CHANGE_BIND,
            )
        ]
        if old_email:
            clear_tasks.append(
                self.redis_util.VerifyCode.delete_verify_code(
                    old_email,
                    VerifyCodeTypeEnum.CHANGE_BIND,
                )
            )
        await asyncio.gather(*clear_tasks)

    async def change_mobile_bind(self, change_mobile_bind_vo: ChangeMobileBindVO) -> None:
        """
        修改手机绑定。

        :param change_mobile_bind_vo: 手机号换绑参数。
        :return: None。
        """
        user_id = ContextVars.token_user_id.get()
        exist_user_id, user = await asyncio.gather(
            db.scalar(select(User.id).where(User.mobile == change_mobile_bind_vo.mobile)),
            db.model_first(select(User).where(User.id == user_id)),
        )
        if exist_user_id is not None:
            raise MyException(ErrorCode.MOBILE_HAS_EXISTS)
        if not user:
            raise MyException(ErrorCode.ACCOUNT_NOT_EXIST)
        old_mobile = user.mobile
        # 验证旧手机号验证码
        if old_mobile and not await self.redis_util.VerifyCode.check_verify_code(
            old_mobile, change_mobile_bind_vo.old_code, VerifyCodeTypeEnum.CHANGE_BIND
        ):
            raise MyException(ErrorCode.CODE_VERIFY_ERROR)
        # 验证新手机号验证码
        if not await self.redis_util.VerifyCode.check_verify_code(
            change_mobile_bind_vo.mobile, change_mobile_bind_vo.code, VerifyCodeTypeEnum.CHANGE_BIND
        ):
            raise MyException(ErrorCode.CODE_VERIFY_ERROR)
        try:
            await db.execute(update(User).where(User.id == user_id).values(mobile=change_mobile_bind_vo.mobile))
        except IntegrityError as e:
            raise MyException(ErrorCode.MOBILE_HAS_EXISTS) from e
        clear_tasks = [
            self.redis_util.VerifyCode.delete_verify_code(
                change_mobile_bind_vo.mobile,
                VerifyCodeTypeEnum.CHANGE_BIND,
            )
        ]
        if old_mobile:
            clear_tasks.append(
                self.redis_util.VerifyCode.delete_verify_code(
                    old_mobile,
                    VerifyCodeTypeEnum.CHANGE_BIND,
                )
            )
        await asyncio.gather(*clear_tasks)

    async def wechat_register(self, register_vo: RegisterVO) -> dict[str, str]:
        """
        微信注册。

        :param register_vo: 注册参数。
        :return: 登录令牌。
        """
        request = ContextVars.request.get()
        context = await self.redis_util.Wechat.get_random_code_context(register_vo.code)
        if not context or context.code_type != WechatCodeTypeEnum.LOGIN or context.user_id is not None:
            raise MyException(ErrorCode.WECHAT_VERIFY_TIMEOUT)
        open_id = context.open_id
        if not open_id:
            raise MyException(ErrorCode.WECHAT_VERIFY_TIMEOUT)
        user = User()
        user.wechat = open_id
        await self._fill_register_base_info(user, request, register_vo)
        async with db.atomic() as session:
            exist_user_id = await session.scalar(
                select(User.id).where(
                    or_(
                        User.username == register_vo.username,
                        User.wechat == open_id,
                    )
                )
            )
            if exist_user_id is not None:
                raise MyException(ErrorCode.ACCOUNT_HAS_EXIST)
            session.add(user)
            try:
                await session.flush()
            except IntegrityError as e:
                raise MyException(ErrorCode.ACCOUNT_HAS_EXIST) from e
        await self.redis_util.Wechat.delete_random_code_openid(register_vo.code)
        asyncio.create_task(self._send_notice(user))
        token = TokenUtil.create_token(user.id, user.username)
        return {"token": token}

    async def get_wechat_applet_code(self, code_type: WechatCodeTypeEnum) -> dict[str, str]:
        """
        获取微信小程序码。

        :param code_type: 二维码用途类型。
        :return: 二维码随机码及图片。
        """
        user_id = ContextVars.token_user_id.get(None)
        if code_type != WechatCodeTypeEnum.LOGIN and user_id is None:
            raise MyException(ErrorCode.TOKEN_IS_EMPTY)
        code = self.wechat_util.get_random_code(code_type.value)
        result = await self.wechat_util.get_applet_code(code)
        await self.redis_util.Wechat.save_random_code_openid(
            code,
            "",
            code_type=code_type.value,
            user_id=None if code_type == WechatCodeTypeEnum.LOGIN else user_id,
        )
        ret = {"code": code, "img": result}
        return ret

    async def check_scan(self, code: str) -> WechatScanResultDTO:
        """
        验证是否已经扫码。

        :param code: 随机码。
        :return: 扫码结果。
        """
        dto = WechatScanResultDTO()
        context = await self.redis_util.Wechat.get_random_code_context(code)
        user_id = ContextVars.token_user_id.get(None)
        if not context or context.code_type not in {
            WechatCodeTypeEnum.LOGIN,
            WechatCodeTypeEnum.CHANGE_BIND_NEW,
        }:
            dto.status = WechatScanResultEnum.EXPIRED
            return dto
        if context.code_type == WechatCodeTypeEnum.CHANGE_BIND_NEW and context.user_id != user_id:
            dto.status = WechatScanResultEnum.EXPIRED
            return dto
        open_id = context.open_id
        if open_id:
            user = await db.model_first(select(User).where(User.wechat == open_id))
            if user:
                dto.status = WechatScanResultEnum.HAS_BIND
                if context.code_type == WechatCodeTypeEnum.LOGIN:
                    dto.token = TokenUtil.create_token(user.id, user.username)
                await self.redis_util.Wechat.delete_random_code_openid(code)
            else:
                dto.status = WechatScanResultEnum.UNBIND
        elif context.cancelled:
            dto.status = WechatScanResultEnum.CANCELLED
        elif context.scanned:
            dto.status = WechatScanResultEnum.SCANNED
        else:
            dto.status = WechatScanResultEnum.NOT_SCAN
        return dto

    async def check_old_scan(self, code: str) -> WechatScanResultDTO:
        """
        换绑微信时验证旧微信。

        :param code: 随机码。
        :return: 扫码结果。
        """
        user_id = ContextVars.token_user_id.get()
        dto = WechatScanResultDTO()
        context = await self.redis_util.Wechat.get_random_code_context(code)
        if not context or context.code_type != WechatCodeTypeEnum.CHANGE_BIND_OLD or context.user_id != user_id:
            dto.status = WechatScanResultEnum.EXPIRED
            return dto
        open_id = context.open_id
        if open_id:
            user = await db.model_first(select(User).where(User.id == user_id))
            if user and user.wechat == open_id:
                # 已绑定,验证成功
                dto.status = WechatScanResultEnum.HAS_BIND
                # 保留旧微信验证结果，最终换绑时还需要再次校验并统一删除
            else:
                dto.status = WechatScanResultEnum.UNBIND
        elif context.cancelled:
            dto.status = WechatScanResultEnum.CANCELLED
        elif context.scanned:
            dto.status = WechatScanResultEnum.SCANNED
        else:
            dto.status = WechatScanResultEnum.NOT_SCAN
        return dto

    async def check_change_password_scan(self, code: str) -> WechatScanResultDTO:
        """
        修改密码时验证微信扫码。

        :param code: 随机码。
        :return: 扫码结果。
        """
        user_id = ContextVars.token_user_id.get()
        dto = WechatScanResultDTO()
        context = await self.redis_util.Wechat.get_random_code_context(code)
        if not context or context.code_type != WechatCodeTypeEnum.CHANGE_PASSWORD or context.user_id != user_id:
            dto.status = WechatScanResultEnum.EXPIRED
            return dto
        open_id = context.open_id
        if open_id:
            user = await db.model_first(select(User).where(User.id == user_id))
            if user and user.wechat == open_id:
                # 已绑定,验证成功
                dto.status = WechatScanResultEnum.HAS_BIND
                # 这里先不删除验证码，修改密码时再次验证并删除
            else:
                dto.status = WechatScanResultEnum.UNBIND
        elif context.cancelled:
            dto.status = WechatScanResultEnum.CANCELLED
        elif context.scanned:
            dto.status = WechatScanResultEnum.SCANNED
        else:
            dto.status = WechatScanResultEnum.NOT_SCAN
        return dto

    async def notify_scan(self, code: str, state: str) -> None:
        """
        标记小程序码已被有效微信扫描，等待用户确认。

        :param code: 服务器生成的二维码随机码。
        :param state: 微信临时登录凭证。
        :return: None。
        """
        if not await self.redis_util.Wechat.exist_random_code_openid(code):
            raise MyException(ErrorCode.WECHAT_VERIFY_TIMEOUT)
        open_id = await self.redis_util.Wechat.get_wechat_code_openid(state)
        if not open_id:
            open_id = await self.wechat_util.get_open_id(state)
        if not open_id:
            raise MyException(ErrorCode.PARAM_ERROR)
        await self.redis_util.Wechat.save_wechat_code_openid(state, open_id)
        if not await self.redis_util.Wechat.mark_random_code_scanned(code):
            raise MyException(ErrorCode.WECHAT_VERIFY_TIMEOUT)

    async def scan_callback(self, code: str, state: str) -> None:
        """
        确认微信扫码并保存随机码对应的 OpenID。

        :param code: 服务器生成的二维码随机码。
        :param state: 微信临时登录凭证。
        :return: None。
        """
        if not await self.redis_util.Wechat.exist_random_code_openid(code):
            raise MyException(ErrorCode.WECHAT_VERIFY_TIMEOUT)
        open_id = await self.redis_util.Wechat.get_wechat_code_openid(state)
        if not open_id:
            open_id = await self.wechat_util.get_open_id(state)
        if not open_id:
            raise MyException(ErrorCode.PARAM_ERROR)
        update_result = await self.redis_util.Wechat.update_random_code_openid(code, open_id)
        if update_result == WechatScanUpdateResult.EXPIRED:
            raise MyException(ErrorCode.WECHAT_VERIFY_TIMEOUT)
        if update_result == WechatScanUpdateResult.CONFLICT:
            raise MyException(ErrorCode.PARAM_ERROR)

    async def cancel_scan(self, code: str, state: str) -> None:
        """
        取消尚未确认的微信扫码操作。

        :param code: 服务器生成的二维码随机码。
        :param state: 微信临时登录凭证。
        :return: None。
        """
        if not await self.redis_util.Wechat.exist_random_code_openid(code):
            raise MyException(ErrorCode.WECHAT_VERIFY_TIMEOUT)
        open_id = await self.redis_util.Wechat.get_wechat_code_openid(state)
        if not open_id:
            open_id = await self.wechat_util.get_open_id(state)
        if not open_id:
            raise MyException(ErrorCode.PARAM_ERROR)
        await self.redis_util.Wechat.save_wechat_code_openid(state, open_id)
        update_result = await self.redis_util.Wechat.cancel_random_code_scan(code)
        if update_result == WechatScanUpdateResult.EXPIRED:
            raise MyException(ErrorCode.WECHAT_VERIFY_TIMEOUT)
        if update_result == WechatScanUpdateResult.CONFLICT:
            raise MyException(ErrorCode.PARAM_ERROR)

    async def bind_wechat(self, wechat_bind_params_vo: WechatBindParamsVO) -> None:
        """
        绑定或换绑微信。

        :param wechat_bind_params_vo: 微信绑定参数。
        :return: None。
        """
        user_id = ContextVars.token_user_id.get()
        new_context = await self.redis_util.Wechat.get_random_code_context(wechat_bind_params_vo.code)
        if (
            not new_context
            or new_context.code_type != WechatCodeTypeEnum.CHANGE_BIND_NEW
            or new_context.user_id != user_id
            or not new_context.open_id
        ):
            raise MyException(ErrorCode.PARAM_ERROR)
        open_id = new_context.open_id
        user = await db.model_first(select(User).where(User.id == user_id))
        if not user:
            raise MyException(ErrorCode.ACCOUNT_NOT_EXIST)
        if user.wechat:
            # 已经绑定过微信, 验证旧微信是否通过验证
            old_context = await self.redis_util.Wechat.get_random_code_context(wechat_bind_params_vo.old_code)
            if (
                not old_context
                or old_context.code_type != WechatCodeTypeEnum.CHANGE_BIND_OLD
                or old_context.user_id != user_id
                or old_context.open_id != user.wechat
            ):
                raise MyException(ErrorCode.PARAM_ERROR)
        try:
            await db.execute(update(User).where(User.id == user_id).values(wechat=open_id))
        except IntegrityError as e:
            raise MyException(ErrorCode.ACCOUNT_HAS_EXIST) from e
        clear_tasks = [self.redis_util.Wechat.delete_random_code_openid(wechat_bind_params_vo.code)]
        if wechat_bind_params_vo.old_code:
            clear_tasks.append(self.redis_util.Wechat.delete_random_code_openid(wechat_bind_params_vo.old_code))
        await asyncio.gather(*clear_tasks)

    async def _get_wechat_open_id(self, code: str) -> str:
        """根据小程序登录凭证获取微信 openid。"""
        open_id = await self.redis_util.Wechat.get_wechat_code_openid(code)
        if not open_id:
            open_id = await self.wechat_util.get_open_id(code)
        if not open_id:
            raise MyException(ErrorCode.PARAM_ERROR)
        await self.redis_util.Wechat.save_wechat_code_openid(code, open_id)
        return open_id

    async def _get_wechat_user(self, code: str) -> User:
        """根据小程序登录凭证获取已绑定的用户实体。"""
        open_id = await self._get_wechat_open_id(code)
        user = await db.model_first(select(User).where(User.wechat == open_id))
        if not user:
            raise MyException(ErrorCode.WECHAT_NOT_BIND)
        return user

    async def get_wechat_user_info(self, code: str) -> UserBaseInfoDTO:
        """
        获取微信用户信息。

        :param code: 微信登录获取的 code。
        :return: 用户基础信息。
        """
        user = await self._get_wechat_user(code)
        dto = UserBaseInfoDTO.model_validate(user, from_attributes=True)
        return dto

    async def create_wechat_login_token(self, code: str) -> dict[str, str]:
        """为已绑定微信的小程序用户签发普通站内登录令牌。

        :param code: 微信登录临时凭证。
        :return: 包含普通站内登录令牌的响应数据。
        """
        user = await self._get_wechat_user(code)
        if user.id is None or not user.wechat:
            raise MyException(ErrorCode.ACCOUNT_NOT_EXIST)
        return {"token": TokenUtil.create_token(user.id, user.username)}

    async def wechat_applet_register(self, register_vo: WechatAppletRegisterVO) -> dict[str, str]:
        """小程序直接创建账号并绑定当前微信。"""
        request = ContextVars.request.get()
        open_id = await self._get_wechat_open_id(register_vo.code)
        user = User(wechat=open_id)
        await self._fill_register_base_info(user, request, register_vo)
        async with db.atomic() as session:
            existing_user = await session.scalar(
                select(User).where(or_(User.username == register_vo.username, User.wechat == open_id))
            )
            if existing_user:
                if existing_user.wechat == open_id:
                    raise MyException(ErrorCode.WECHAT_HAS_BIND)
                raise MyException(ErrorCode.ACCOUNT_HAS_EXIST)
            session.add(user)
            try:
                await session.flush()
            except IntegrityError as e:
                raise MyException(ErrorCode.ACCOUNT_HAS_EXIST) from e
        await self.redis_util.Wechat.delete_random_code_openid(register_vo.code)
        asyncio.create_task(self._send_notice(user))
        return {"token": TokenUtil.create_token(user.id, user.username)}

    async def _send_notice(self, user: User):
        notice_dto = NoticeSaveDTO()
        notice_dto.title = "欢迎加入心悦心享"
        notice_dto.content = (
            f"Hi~ {user.nickname}，在这里你可以发布你的文章、图片等，记录生活中的点点滴滴，希望你能喜欢❤️"
        )
        notice_dto.notice_type = NoticeTypeEnum.SYSTEM
        notice_dto.user_id = user.id
        await self.kafka_util.send_notice(notice_dto)
        notice_dto.detail.from_user = await manager.get_user_info(user.id, UserBaseInfoDTO)
        await manager.send_message(WSMessageDTO[NoticeSaveDTO](message=notice_dto))
