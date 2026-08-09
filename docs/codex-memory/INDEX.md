# Codex Memory 索引

- [2026-08-09 小程序统一用户 token](entries/2026-08-09-unified-user-token.md)：小程序注册、微信登录和账号密码登录共用普通 JWT，移除笔记专用令牌与 `x-note-session` 校验。
- [2026-08-08 小程序直接注册账号](entries/2026-08-08-wechat-applet-register.md)：小程序注册支持选填昵称并复用公共接口检查用户名重复，成功后由前端刷新笔记和个人中心。
- [2026-08-09 AI 资讯定时生成草稿](entries/2026-08-09-ai-news-generation.md)：scheduler 任务已类化并注入公共资源服务；强制截断相关文章推荐和版权尾部，去除图片后过滤少于 500 字正文，按链接去重并限制单次数量，默认不自动发布。
- [2026-08-09 分类管理新增权限缺失](entries/2026-08-09-category-create-permission.md)：分类新增页面/API 已存在，旧数据库缺少 `category:create` 角色授权；执行幂等 SQL 补齐默认管理员权限。
