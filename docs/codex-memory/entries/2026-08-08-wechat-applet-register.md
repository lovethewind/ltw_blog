# 小程序直接注册账号与统一登录

小程序未绑定微信时可调用 `/api/user/common/wechat/appletRegister`，提交 `wx.login` 的 code、用户名、密码和可选昵称；昵称为空时由小程序请求层发送用户名作为昵称，后端无需改动。个人中心整行注册引导文案使用红色加粗显示；输入用户名失焦时复用 `/api/common/common/validAccountExists` 做前置重复检查，已存在时由小程序提示并阻止提交；注册接口仍在事务中做唯一性校验。注册和微信登录接口都返回 `TokenUtil.create_token` 生成的普通用户 JWT，不再创建或校验微信专用笔记令牌；笔记接口通过现有 `web_token` 读取用户 ID，因此没有微信绑定的账号也能访问自己的笔记。微信登录接口为 `/api/user/common/wechat/login`。
