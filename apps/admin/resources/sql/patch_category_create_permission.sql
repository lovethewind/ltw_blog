-- 分类管理新增权限修复 SQL，仅生成不自动执行。
-- 用于已经初始化过旧版菜单数据的数据库；脚本可重复执行。

-- 若旧数据库缺少按钮菜单，则补齐 category:create。
INSERT INTO `t_menu`
(`id`, `create_time`, `update_time`, `parent_id`, `code`, `name`, `menu_type`, `route_name`, `path`, `component`, `icon`, `hidden`, `always_show`, `is_out_link`, `index`, `is_active`)
SELECT UUID_SHORT(), NOW(), NOW(), parent.id, 'category:create', '新增', 2, '', '', '', '', 0, 0, 0, 202002, 1
FROM `t_menu` AS parent
WHERE parent.code = 'content:category'
  AND NOT EXISTS (
    SELECT 1
    FROM `t_menu`
    WHERE `code` = 'category:create'
  );

-- 默认管理员角色补上该按钮权限；自定义角色仍通过角色管理页面单独授权。
INSERT IGNORE INTO `t_role_menu`
(`id`, `create_time`, `update_time`, `role_id`, `menu_id`)
SELECT UUID_SHORT(), NOW(), NOW(), role.id, menu.id
FROM `t_role` AS role
JOIN `t_menu` AS menu ON menu.code = 'category:create'
WHERE role.code IN ('super_admin', 'admin')
  AND role.is_active = 1;
