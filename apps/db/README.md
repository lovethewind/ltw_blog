# 数据库结构与迁移

`db.sql` 是当前完整数据库结构，`alembic` 目录负责版本化迁移。
`alembic/statements` 中的 SQL 是 Alembic 版本的固定输入，不应在发布后修改或删除。

空数据库可直接执行 `alembic upgrade head`，迁移会从完整基础结构开始依次建表。

已有线上数据库已经执行到 `20260718210000_create_note_tables.sql`、已经手动完成最终结构对齐，
但尚未执行 `20260727210000_update_note_sync_content_and_source_management.sql` 时，首次接入执行：

```bash
alembic -c apps/db/alembic.ini stamp 20260718210000
alembic -c apps/db/alembic.ini upgrade head
```

`stamp` 只登记已有结构，不执行 SQL；随后的 `upgrade` 会执行四项合并变更，并将数据库升级到
`20260727210000`。

当前已有数据库若已具备 `20260727210000` 的完整结构，可直接登记当前版本：

```bash
alembic -c apps/db/alembic.ini stamp 20260727210000
```

执行迁移前应备份数据库，并确认 `make db-check` 无差异。

后续数据库结构变更统一使用：

```bash
make db-revision message="迁移说明"
make db-check
make db-upgrade
```
