# 业务上传与资源引用同步

业务上传不能只拿 OSS 签名：公开端和后台端签发上传地址时统一通过 `apps/base/service/source_service.py` 创建 `PENDING` 资源记录。后台上传参数支持传入目标 `userId`，文章、图片、图册、网站和用户头像编辑场景由前端传递目标用户 ID。

后台保存、更新、删除用户头像/背景、文章正文及封面附件、图片原图/缩略图、图册封面、网站封面和友链封面时，都要调用 `SourceService` 同步或解除 `SourceReference`。公开网站投稿也要同步封面引用。新增业务类型使用 `SourceOwnerTypeEnum.WEBSITE` 和 `LINK`，资源菜单/API 与此需求无关。

资源引用同步必须和业务写入共用事务：后台 DAO 的创建、更新、删除方法支持传入 `AsyncSession`，对应 Service 在 `db.atomic()` 内先调用 DAO，再调用 `SourceService`；未传 session 时保留 DAO 原有的独立事务兼容行为。
