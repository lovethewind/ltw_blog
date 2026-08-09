# 分类管理新增权限缺失

现象：后台“分类管理”页面已有创建 API、表单和“新增分类”按钮，但按钮受 `category:create` 权限控制；旧数据库的角色菜单数据未同步该按钮权限，导致管理员只能看到编辑和删除。

处理：新增 `apps/admin/resources/sql/patch_category_create_permission.sql`，幂等补齐 `category:create` 菜单及默认 `admin`、`super_admin` 角色授权；不绕过前端权限判断和后端 `@permission` 校验。执行 SQL 后重新登录或刷新权限缓存即可显示按钮。
