import argparse
import asyncio
import json
import re
from dataclasses import asdict, dataclass, field
from typing import Any
from urllib.parse import urlsplit

from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from apps.base.core.depend_inject import GetValue
from apps.base.core.sqlalchemy.base_model import BaseModel
from apps.base.core.sqlalchemy.session import close_sqlalchemy_engine, sqlalchemy_session
from apps.base.models.article import Article
from apps.base.models.chat import ChatGroup, ChatMessage
from apps.base.models.comment import Comment
from apps.base.models.link import Link
from apps.base.models.message import Message
from apps.base.models.note import Note, NoteHistory
from apps.base.models.notice import Notice
from apps.base.models.picture import Picture, PictureAlbum
from apps.base.models.source import Source
from apps.base.models.user import User
from apps.base.models.website import Website
from apps.web.config.server_config import init_container_config

HTTP_URL_PATTERN = re.compile(
    r"http://(?P<authority>[^\s/\"'<>[\](){},;]+)",
    re.IGNORECASE,
)
QUERY_BATCH_SIZE = 200


@dataclass(frozen=True)
class ModelFields:
    """需要检查 OSS 地址的模型字段。"""

    model: type[BaseModel]
    fields: tuple[str, ...]


@dataclass
class ModelReport:
    """单张表的 OSS 地址迁移统计。"""

    scanned_rows: int = 0
    changed_rows: int = 0
    replacements: int = 0
    changed_fields: dict[str, int] = field(default_factory=dict)


@dataclass
class MigrationReport:
    """OSS 地址 HTTPS 迁移统计。"""

    hosts: list[str]
    scanned_rows: int = 0
    changed_rows: int = 0
    replacements: int = 0
    tables: dict[str, ModelReport] = field(default_factory=dict)


MODEL_FIELDS = (
    ModelFields(Source, ("url",)),
    ModelFields(Article, ("cover", "cover_thumb", "attach_list", "content", "original_url")),
    ModelFields(Note, ("content",)),
    ModelFields(NoteHistory, ("content",)),
    ModelFields(User, ("avatar", "background")),
    ModelFields(Picture, ("url", "thumb_url")),
    ModelFields(PictureAlbum, ("cover",)),
    ModelFields(ChatMessage, ("content", "attach")),
    ModelFields(ChatGroup, ("avatar",)),
    ModelFields(Comment, ("content",)),
    ModelFields(Message, ("avatar", "content")),
    ModelFields(Notice, ("content", "detail")),
    ModelFields(Link, ("cover", "url")),
    ModelFields(Website, ("cover", "url")),
)


def parse_args() -> argparse.Namespace:
    """
    解析 OSS 地址迁移命令参数。

    :return: 命令参数。
    """
    parser = argparse.ArgumentParser(description="将历史 OSS 地址的 http:// 前缀迁移为 https://")
    parser.add_argument(
        "--host",
        action="append",
        default=[],
        help="额外需要迁移的 OSS/CDN 域名，可重复传入；默认读取当前 OSS 配置",
    )
    parser.add_argument(
        "--execute",
        action="store_true",
        help="实际写入数据库；默认只读审计",
    )
    return parser.parse_args()


def normalize_host(value: str | None) -> str:
    """
    将域名或完整 URL 规范化为小写 authority。

    :param value: 域名或完整 URL。
    :return: 规范化后的 authority；无有效域名时返回空字符串。
    """
    normalized_value = str(value or "").strip()
    if not normalized_value:
        return ""
    parsed = urlsplit(normalized_value if "://" in normalized_value else f"//{normalized_value}")
    return parsed.netloc.lower().rstrip(".")


def get_oss_hosts(extra_hosts: list[str]) -> set[str]:
    """
    从应用配置和命令参数中收集允许迁移的 OSS 域名。

    :param extra_hosts: 命令行补充的 OSS/CDN 域名。
    :return: 规范化后的 OSS 域名集合。
    """
    cdn_domain = normalize_host(GetValue("aliyun.oss.cdn-domain"))
    endpoint = normalize_host(GetValue("aliyun.oss.endpoint"))
    bucket_name = str(GetValue("aliyun.oss.bucket") or "").strip()
    hosts = {normalize_host(item) for item in extra_hosts}
    if cdn_domain:
        hosts.add(cdn_domain)
    if endpoint and bucket_name:
        hosts.add(f"{bucket_name.lower()}.{endpoint}")
    hosts.discard("")
    return hosts


def replace_oss_http_urls(value: str, hosts: set[str]) -> tuple[str, int]:
    """
    将字符串中指定 OSS 域名的 HTTP 地址替换为 HTTPS。

    :param value: 普通文本、HTML 或 Markdown 内容。
    :param hosts: 允许替换的 OSS 域名集合。
    :return: 替换后的字符串和替换次数。
    """
    normalized_hosts = {normalize_host(item) for item in hosts}
    replacements = 0

    def replace_match(match: re.Match[str]) -> str:
        """
        替换单个匹配到的 OSS 地址协议。

        :param match: HTTP 地址正则匹配结果。
        :return: 原地址或升级为 HTTPS 的地址前缀。
        """
        nonlocal replacements
        authority = match.group("authority")
        if normalize_host(authority) not in normalized_hosts:
            return match.group(0)
        replacements += 1
        return f"https://{authority}"

    return HTTP_URL_PATTERN.sub(replace_match, value), replacements


def replace_oss_http_values(value: Any, hosts: set[str]) -> tuple[Any, int]:
    """
    递归替换字符串或 JSON 结构中的 OSS HTTP 地址。

    :param value: 字符串、列表、元组、字典或其他字段值。
    :param hosts: 允许替换的 OSS 域名集合。
    :return: 替换后的值和替换次数。
    """
    if isinstance(value, str):
        return replace_oss_http_urls(value, hosts)
    if isinstance(value, list):
        result: list[Any] = []
        replacements = 0
        for item in value:
            replaced_item, item_replacements = replace_oss_http_values(item, hosts)
            result.append(replaced_item)
            replacements += item_replacements
        return result, replacements
    if isinstance(value, tuple):
        result_items: list[Any] = []
        replacements = 0
        for item in value:
            replaced_item, item_replacements = replace_oss_http_values(item, hosts)
            result_items.append(replaced_item)
            replacements += item_replacements
        return tuple(result_items), replacements
    if isinstance(value, dict):
        result_dict: dict[Any, Any] = {}
        replacements = 0
        for key, item in value.items():
            replaced_item, item_replacements = replace_oss_http_values(item, hosts)
            result_dict[key] = replaced_item
            replacements += item_replacements
        return result_dict, replacements
    return value, 0


async def migrate_model(
    session: AsyncSession,
    model_fields: ModelFields,
    hosts: set[str],
    execute: bool,
) -> ModelReport:
    """
    审计并按需迁移单张表内的 OSS 地址。

    写入时显式保留原 ``update_time``，避免迁移改变业务更新时间和排序。

    :param session: 数据库会话。
    :param model_fields: 模型及需要检查的字段。
    :param hosts: 允许替换的 OSS 域名集合。
    :param execute: 是否实际写入。
    :return: 单张表的迁移统计。
    """
    model = model_fields.model
    selected_fields = tuple(getattr(model, name) for name in model_fields.fields)
    report = ModelReport()
    last_id = 0
    while True:
        result = await session.execute(
            select(model.id, model.update_time, *selected_fields)
            .where(model.id > last_id)
            .order_by(model.id)
            .limit(QUERY_BATCH_SIZE)
        )
        rows = result.all()
        if not rows:
            break
        for row in rows:
            report.scanned_rows += 1
            changes: dict[str, Any] = {}
            row_replacements = 0
            for index, field_name in enumerate(model_fields.fields, start=2):
                replaced_value, replacements = replace_oss_http_values(row[index], hosts)
                if not replacements:
                    continue
                changes[field_name] = replaced_value
                row_replacements += replacements
                report.changed_fields[field_name] = report.changed_fields.get(field_name, 0) + replacements
            if not changes:
                continue
            report.changed_rows += 1
            report.replacements += row_replacements
            if execute:
                changes["update_time"] = row[1]
                await session.execute(update(model).where(model.id == row[0]).values(**changes))
        last_id = rows[-1][0]
    return report


async def migrate(session: AsyncSession, hosts: set[str], execute: bool) -> MigrationReport:
    """
    审计并按需迁移全部历史 OSS 地址。

    :param session: 数据库会话。
    :param hosts: 允许替换的 OSS 域名集合。
    :param execute: 是否实际写入。
    :return: 完整迁移统计。
    """
    report = MigrationReport(hosts=sorted(hosts))
    for model_fields in MODEL_FIELDS:
        table_name = model_fields.model.__tablename__
        model_report = await migrate_model(session, model_fields, hosts, execute)
        report.tables[table_name] = model_report
        report.scanned_rows += model_report.scanned_rows
        report.changed_rows += model_report.changed_rows
        report.replacements += model_report.replacements
    if execute:
        await session.commit()
    return report


async def run(extra_hosts: list[str], execute: bool) -> MigrationReport:
    """
    初始化数据库环境并运行 OSS 地址迁移。

    :param extra_hosts: 命令行补充的 OSS/CDN 域名。
    :param execute: 是否实际写入。
    :return: 完整迁移统计。
    """
    init_container_config()
    hosts = get_oss_hosts(extra_hosts)
    if not hosts:
        raise ValueError("未找到 OSS/CDN 域名，请检查配置或通过 --host 显式指定")
    try:
        async with sqlalchemy_session() as session:
            return await migrate(session, hosts, execute)
    finally:
        await close_sqlalchemy_engine()


def main() -> int:
    """
    执行历史 OSS 地址 HTTPS 迁移命令。

    :return: 进程退出码。
    """
    args = parse_args()
    report = asyncio.run(run(args.host, args.execute))
    print(json.dumps(asdict(report), ensure_ascii=False, indent=2))
    if not args.execute:
        print("当前为只读审计；确认报告后使用 --execute 才会写入数据库。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
