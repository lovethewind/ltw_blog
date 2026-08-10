from typing import Any, TypeVar

from sqlalchemy import Select, delete, func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from apps.base.core.sqlalchemy.base_model import BaseModel
from apps.base.core.sqlalchemy.db_helper import db

T = TypeVar("T", bound=BaseModel)


async def _paginate(stmt: Select[tuple[T]], current: int, size: int, *order_by: Any) -> tuple[list[T], int]:
    """
    执行后台列表分页查询。

    :param stmt: 查询语句。
    :param current: 当前页码。
    :param size: 每页条数。
    :param order_by: 排序字段。
    :return: 数据列表和总数。
    """
    offset, limit = db.page(current, size)
    total = await db.scalar(select(func.count()).select_from(stmt.order_by(None).subquery()))
    records = await db.model_all(stmt.order_by(*order_by).offset(offset).limit(limit))
    return list(records), int(total or 0)


async def _create(model: type[T], data: dict[str, Any], session: AsyncSession | None = None) -> T:
    """
    创建后台管理模型。

    :param model: 模型类。
    :param data: 创建数据。
    :param session: 可复用的数据库会话。
    :return: 创建后的模型对象。
    """
    if session is None:
        async with db.atomic() as atomic_session:
            return await _create(model, data, session=atomic_session)
    item = model(**data)
    session.add(item)
    await session.flush()
    await session.refresh(item)
    return item


async def _update(item: T, data: dict[str, Any], session: AsyncSession | None = None) -> T:
    """
    更新后台管理模型。

    :param item: 模型对象。
    :param data: 更新数据。
    :param session: 可复用的数据库会话。
    :return: 更新后的模型对象。
    """
    if not data:
        return item
    for key, value in data.items():
        setattr(item, key, value)
    stmt = update(type(item)).where(type(item).id == item.id).values(**data)
    if session is None:
        await db.execute(stmt)
    else:
        await session.execute(stmt)
    return item


async def _delete(model: type[T], item_id: int, session: AsyncSession | None = None) -> None:
    """
    根据主键删除后台管理模型。

    :param model: 模型类。
    :param item_id: 主键 ID。
    :param session: 可复用的数据库会话。
    :return: None。
    """
    stmt = delete(model).where(model.id == item_id)
    if session is None:
        await db.execute(stmt)
    else:
        await session.execute(stmt)
