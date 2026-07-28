import asyncio
import importlib
import pkgutil
from logging.config import fileConfig
from typing import Any

from alembic import context
from sqlalchemy import Connection, pool
from sqlalchemy.ext.asyncio import async_engine_from_config

import apps.base.models
from apps.base.core.depend_inject import GetValue
from apps.base.core.sqlalchemy.base_model import BaseModel
from apps.base.core.sqlalchemy.session import build_sqlalchemy_url
from apps.web.config.server_config import init_container_config

config = context.config

if config.config_file_name is not None:
    fileConfig(config.config_file_name)


def load_model_metadata() -> None:
    """
    导入全部 SQLAlchemy 模型，使声明式元数据完整注册。

    :return: None。
    """
    for module_info in pkgutil.iter_modules(apps.base.models.__path__, prefix=f"{apps.base.models.__name__}."):
        if not module_info.ispkg:
            importlib.import_module(module_info.name)


def configure_database_url() -> None:
    """
    从项目配置中心读取数据库地址并写入 Alembic 配置。

    :return: None。
    """
    init_container_config()
    sqlalchemy_config: dict[str, Any] = GetValue("app.db.sqlalchemy")
    sqlalchemy_url = build_sqlalchemy_url(sqlalchemy_config)
    config.set_main_option("sqlalchemy.url", sqlalchemy_url.replace("%", "%%"))


load_model_metadata()
configure_database_url()
target_metadata = BaseModel.metadata


def run_migrations_offline() -> None:
    """
    在不创建数据库连接的情况下生成迁移 SQL。

    :return: None。
    """
    context.configure(
        url=config.get_main_option("sqlalchemy.url"),
        target_metadata=target_metadata,
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
        compare_type=True,
        compare_server_default=False,
        autogenerate_plugins=[
            "alembic.autogenerate.*",
            "~alembic.autogenerate.comments",
        ],
    )
    with context.begin_transaction():
        context.run_migrations()


def do_run_migrations(connection: Connection) -> None:
    """
    使用同步适配连接执行迁移。

    :param connection: SQLAlchemy 同步连接。
    :return: None。
    """
    context.configure(
        connection=connection,
        target_metadata=target_metadata,
        compare_type=True,
        compare_server_default=False,
        autogenerate_plugins=[
            "alembic.autogenerate.*",
            "~alembic.autogenerate.comments",
        ],
    )
    with context.begin_transaction():
        context.run_migrations()


async def run_async_migrations() -> None:
    """
    创建异步数据库连接并运行 Alembic 迁移。

    :return: None。
    """
    connectable = async_engine_from_config(
        config.get_section(config.config_ini_section, {}),
        prefix="sqlalchemy.",
        poolclass=pool.NullPool,
    )
    try:
        async with connectable.connect() as connection:
            await connection.run_sync(do_run_migrations)
    finally:
        await connectable.dispose()


def run_migrations_online() -> None:
    """
    在在线模式下执行异步数据库迁移。

    :return: None。
    """
    asyncio.run(run_async_migrations())


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
