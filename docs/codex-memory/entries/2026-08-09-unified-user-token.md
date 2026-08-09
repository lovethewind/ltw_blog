# 小程序统一用户 token

小程序笔记不再使用微信 openid 绑定的专用会话。`/api/user/common/wechat/login`、账号密码登录和小程序注册均返回 `TokenUtil.create_token(user.id, user.username)` 的普通 JWT；中间件移除 `x-note-session` 校验，笔记服务沿用 `ContextVars.token_user_id` 读取普通 `web_token`。没有微信号的用户只要拥有账号和普通 token，仍可使用笔记；微信接口仅用于无 token 时查询当前微信绑定资料或登录。
