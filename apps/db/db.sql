create database ltw_db default character set utf8mb4 collate utf8mb4_unicode_ci;

use ltw_db;

create table t_user
(
    id              bigint primary key comment '记录id',
    uid             bigint       not null comment '用户uid',
    username        varchar(20)  not null unique comment '用户名',
    `password`      varchar(256) not null comment '密码',
    nickname        varchar(20)  not null comment '昵称',
    gender          int          not null default 0 comment '性别(0:保密 1:男 2:女)',
    avatar          varchar(512) not null comment '头像',
    email           varchar(128) unique comment '邮箱',
    mobile          varchar(20) unique comment '手机号',
    wechat          varchar(128) unique comment '微信号',
    register_time   datetime     not null comment '注册时间',
    last_login_time datetime comment '最后登录时间',
    last_login_ip   varchar(20)  not null default '' comment '最后登录IP',
    summary         varchar(100) not null default '' comment '个性签名',
    background      varchar(512) not null default '' comment '个人中心背景图',
    address         varchar(100) not null default '' comment '地址',
    is_official     bool         not null default false comment '是否是官方用户',
    create_time     datetime     not null comment '创建时间',
    update_time     datetime     not null comment '更新时间',
    unique index unique_username (username),
    unique index unique_uid (uid),
    unique index unique_email (email),
    unique index unique_mobile (mobile),
    unique index unique_wechat (wechat)
) comment '用户表';


create table t_user_restriction
(
    id            bigint primary key comment '记录id',
    user_id       bigint        not null comment '用户id',
    restrict_type int           not null comment '限制类型(1:封禁 2:禁言)',
    start_time    datetime comment '限制开始时间',
    end_time      datetime comment '限制结束时间',
    is_forever    bool          not null default false comment '是否是永久限制',
    reason        varchar(1000) not null default '' comment '限制原因',
    is_cancel     bool          not null default false comment '是否解除',
    cancel_reason varchar(1000) not null default '' comment '解除原因',
    cancel_time   datetime comment '解除时间',
    create_time   datetime      not null comment '创建时间',
    update_time   datetime      not null comment '更新时间',
    index idx_user_id_is_cancel (user_id, is_cancel)
) comment '用户限制表';

create table t_user_settings
(
    id            bigint primary key comment '记录id',
    user_id       bigint        not null comment '用户id',
    setting_key   varchar(100)  not null comment '设置键',
    setting_value varchar(1000) not null comment '设置值',
    create_time   datetime      not null comment '创建时间',
    update_time   datetime      not null comment '更新时间',
    index idx_user_id_setting_key (user_id, setting_key)
) comment '用户配置表';


create table t_role
(
    id            bigint primary key comment '记录id',
    `code`        varchar(20)  not null unique comment '角色标识',
    `name`        varchar(20)  not null comment '角色名称',
    `description` varchar(128) not null default '' comment '角色描述',
    is_active     bool         not null default true comment '是否激活',
    create_time   datetime     not null comment '创建时间',
    update_time   datetime     not null comment '更新时间'
) comment '角色表';

create table t_user_role
(
    id          bigint primary key comment '记录id',
    user_id     bigint   not null comment '用户id',
    role_id     bigint   not null comment '角色id',
    create_time datetime not null comment '创建时间',
    update_time datetime not null comment '更新时间',
    unique index unique_user_role_id (user_id, role_id)
) comment '用户角色表';

create table t_menu
(
    id          bigint primary key comment '记录id',
    parent_id   bigint      not null comment '所属上级',
    `code`      varchar(50) unique comment '权限标识',
    `name`      varchar(20) not null comment '名称',
    menu_type   int         not null comment '类型(0:目录 1:菜单 2:按钮[权限])',
    route_name  varchar(20) not null default '' comment '路由名',
    `path`      varchar(50) not null default '' comment '路由地址',
    component   varchar(50) not null default '' comment '组件路径',
    icon        varchar(50) not null default '' comment '图标',
    hidden      bool        not null default false comment '是否隐藏',
    always_show bool        not null default false comment '总是层级显示',
    is_out_link bool        not null default false comment '是否是外链',
    `index`     int         not null default 100000 comment '排序(越小越在前)',
    is_active   bool        not null default true comment '是否激活',
    create_time datetime    not null comment '创建时间',
    update_time datetime    not null comment '更新时间'
) comment '菜单表';

create table t_role_menu
(
    id          bigint primary key comment '记录id',
    role_id     bigint   not null comment '角色id',
    menu_id     bigint   not null comment '权限(菜单)id',
    create_time datetime not null comment '创建时间',
    update_time datetime not null comment '更新时间',
    unique index unique_role_menu_id (role_id, menu_id)
) comment '角色菜单表';

create table t_article
(
    id           bigint primary key comment '记录id',
    user_id      bigint       not null comment '用户id',
    title        varchar(100) not null comment '标题',
    cover        varchar(512) not null comment '封面',
    cover_thumb  varchar(512) not null default '' comment '封面缩略图',
    category_id  bigint       not null comment '分类id',
    tag_list     json         not null comment '标签列表',
    attach_list  json         not null comment '附件列表',
    content      mediumtext   not null comment '内容',
    is_markdown  bool         not null default false comment '是否是Markdown格式',
    is_original  bool         not null default true comment '是否是原创',
    original_url varchar(512) not null default '' comment '原文链接',
    `status`     int          not null default 100000 comment '文章状态 1:草稿 2:已发布 3:待审核 4:回收站',
    hot_score    decimal(20, 6) not null default 0 comment '热门分数',
    recommend_score decimal(20, 6) not null default 0 comment '推荐分数',
    recommend_weight int      not null default 0 comment '人工推荐权重',
    is_deleted   bool         not null default false comment '是否已删除(实现逻辑删除)',
    edit_time    datetime comment '最后编辑时间',
    create_time  datetime     not null comment '创建时间',
    update_time  datetime     not null comment '更新时间',
    index idx_user_id_is_deleted_status (user_id, is_deleted, status),
    index idx_article_hot_sort (is_deleted, status, hot_score desc, id desc),
    index idx_article_recommend_sort (is_deleted, status, recommend_score desc, id desc)
) comment '文章表';

create table t_category
(
    id            bigint primary key comment '记录id',
    `name`        varchar(20)   not null comment '分类名',
    `description` varchar(1000) not null comment '描述',
    `index`       int           not null default 100000 comment '排序(越小越在前)',
    is_active     bool          not null default true comment '是否激活',
    create_time   datetime      not null comment '创建时间',
    update_time   datetime      not null comment '更新时间'
) comment '分类表';

create table t_tag
(
    id            bigint primary key comment '记录id',
    parent_id     bigint        not null comment '所属父级',
    `name`        varchar(20)   not null comment '标签名',
    `description` varchar(1000) not null comment '描述',
    `level`       int           not null default 0 comment '层级(1:分类层 2:展示层)',
    `index`       int           not null default 100000 comment '排序(越小越在前)',
    is_active     bool          not null default true comment '是否激活',
    create_time   datetime      not null comment '创建时间',
    update_time   datetime      not null comment '更新时间'
) comment '标签表';

create table t_comment
(
    id             bigint primary key comment '记录id',
    user_id        bigint   not null comment '用户id',
    obj_id         bigint   not null comment '对象id',
    obj_type       int      not null comment '对象类型 1:文章 5:图片',
    parent_id      bigint   not null default 0 comment '父评论id(0:一级评论)',
    reply_user_id  bigint   not null default 0 comment '回复的评论所属用户id',
    first_level_id bigint   not null default 0 comment '一级评论id(0:一级评论), 便于查询',
    content        text     not null comment '评论内容',
    `status`       int      not null default 1 comment '评论状态 1:通过 2:审核中 3:已删除',
    create_time    datetime not null comment '创建时间',
    update_time    datetime not null comment '更新时间',
    index idx_user_id_obj_type_status (user_id, obj_type, status),
    index idx_obj_id_obj_type_status (obj_id, obj_type, status),
    index idx_first_level_id_status (first_level_id, status)
) comment '评论表';

create table t_config
(
    id            bigint primary key comment '记录id',
    `name`        varchar(50)   not null comment '配置key',
    `value`       text          not null comment '配置value',
    `description` varchar(1000) not null default '' comment '配置说明',
    is_active     bool          not null default true comment '是否启用',
    create_time   datetime      not null comment '创建时间',
    update_time   datetime      not null comment '更新时间',
    index idx_name (`name`)
) comment '配置表';

create table t_action
(
    id          bigint primary key comment '记录id',
    user_id     bigint   not null comment '用户id',
    obj_id      bigint   not null comment '点赞对象对象id',
    obj_type    int      not null comment '对象类型 1:文章 2:评论 3:用户',
    action_type int      not null comment '动作类型 1:点赞/喜欢 2:收藏 3:关注 4:访问量',
    `status`    bool     not null default false comment '状态 true:已XX false:未XX',
    create_time datetime not null comment '创建时间',
    update_time datetime not null comment '更新时间',
    index idx_user_id_together (user_id, obj_id, obj_type, action_type)
) comment '行为表';

create table t_action_count
(
    id          bigint primary key comment '记录id',
    obj_id      bigint   not null comment '点赞对象对象id',
    obj_type    int      not null comment '对象类型 1:文章 2:评论 3:用户',
    action_type int      not null comment '动作类型 1:点赞 2:喜欢 3:收藏 4:关注 5:访问量',
    count       int      not null default 0 comment '统计数量',
    create_time datetime not null comment '创建时间',
    update_time datetime not null comment '更新时间',
    index idx_obj_id_together (obj_id, obj_type, action_type)
) comment '行为统计表';


create table t_job
(
    id              bigint primary key comment '任务id',
    `name`          varchar(64)   not null comment '任务名称',
    `group`         varchar(64)   not null default 'DEFAULT' comment '任务组名',
    invoke_target   varchar(500)  not null comment '调用目标字符串',
    cron_expression varchar(255)  not null comment 'cron执行表达式',
    misfire_policy  tinyint       not null default 3 comment '计划执行策略（1:立即执行 2:执行一次 3:放弃执行）',
    concurrent      bool          not null default false comment '是否并发执行',
    `status`        tinyint       not null default 1 comment '状态（1:正常 2:暂停）',
    create_user_id  bigint        not null comment '创建者',
    update_user_id  bigint comment '更新者',
    `description`   varchar(1000) not null default '' comment '备注信息',
    create_time     datetime      not null comment '创建时间',
    update_time     datetime      not null comment '更新时间'
) comment '定时任务表';

create table t_link
(
    id          bigint primary key comment '记录id',
    `name`      varchar(100)  not null comment '网站名',
    cover       varchar(300)  not null comment '封面',
    introduce   varchar(1000) not null comment '简介',
    url         varchar(100)  not null comment 'url',
    email       varchar(100)  not null default '' comment '联系人邮箱',
    `index`     int           not null default 100000 comment '排序',
    `status`    int           not null default 2 comment '审核状态: 1: 已通过 2:审核中 3:拒绝',
    description varchar(1000) not null comment '说明',
    create_time datetime      not null comment '创建时间',
    update_time datetime      not null comment '更新时间'
) comment '友情链接表';

create table t_message
(
    id             bigint primary key comment '记录id',
    user_id        bigint       not null default 0 comment '用户id',
    avatar         varchar(300) comment '头像',
    nickname       varchar(30) comment '昵称',
    email          varchar(100) comment '联系人邮箱',
    content        mediumtext   not null comment '留言内容',
    address        varchar(100) not null default '' comment '地址',
    parent_id      bigint       not null default 0 comment '父评论id(0:一级评论)',
    reply_user_id  bigint       not null default 0 comment '回复的留言所属用户id',
    first_level_id bigint       not null default 0 comment '一级评论id(0:一级评论), 便于查询',
    create_time    datetime     not null comment '创建时间',
    update_time    datetime     not null comment '更新时间',
    index idx_first_level_id (first_level_id)
) comment '留言表';

create table t_picture
(
    id          bigint primary key comment '记录id',
    user_id     bigint       not null comment '用户id',
    album_id    bigint       not null comment '图册id',
    description varchar(200) not null comment '图片描述',
    url         varchar(512) not null comment '图片地址',
    thumb_url   varchar(512) not null default '' comment '图片缩略图',
    size        int          not null default 0 comment '图片大小',
    width       int          not null default 0 comment '图片宽度',
    height      int          not null default 0 comment '图片高度',
    like_count  bigint       not null default 0 comment '点赞量',
    comment_count bigint     not null default 0 comment '评论量',
    status      int          not null default 1 comment '状态 1:已通过 2:审核中 3:拒绝',
    create_time datetime     not null comment '创建时间',
    update_time datetime     not null comment '更新时间',
    index idx_user_id_status (user_id, status),
    index idx_album_id_status (album_id, status),
    index idx_picture_like_sort (status, album_id, like_count desc, id desc),
    index idx_picture_comment_sort (status, album_id, comment_count desc, id desc)
) comment '图片表';

create table t_picture_album
(
    id          bigint primary key comment '记录id',
    user_id     bigint       not null comment '用户id',
    name        varchar(20)  not null comment '图册名',
    description varchar(200) not null comment '图册描述',
    cover       varchar(512) not null comment '图册封面',
    status      int          not null default 1 comment '状态 1:已通过 2:审核中 3:拒绝',
    album_type  int          not null default 2 comment '类型 1公开 2私密',
    create_time datetime     not null comment '创建时间',
    update_time datetime     not null comment '更新时间',
    index idx_user_id_status (user_id, status),
    index idx_album_type_status (album_type, status)
) comment '图库分类表';

create table t_website
(
    id          bigint primary key comment '记录id',
    user_id     bigint        not null comment '用户id',
    `name`      varchar(100)  not null comment '网站名',
    category_id bigint        not null comment '分类id',
    cover       varchar(300)  not null comment '封面',
    introduce   varchar(1000) not null comment '简介',
    url         varchar(100)  not null comment 'url',
    `index`     int           not null default 100000 comment '排序',
    `status`    int           not null default 1 comment '审核状态: 1: 已通过 2:审核中 3:拒绝',
    create_time datetime      not null comment '创建时间',
    update_time datetime      not null comment '更新时间',
    index idx_status (status)
) comment '网站导航表';

create table t_website_category
(
    id          bigint primary key comment '记录id',
    `name`      varchar(100) not null comment '分类名',
    `index`     int          not null default 100000 comment '排序',
    create_time datetime     not null comment '创建时间',
    update_time datetime     not null comment '更新时间'
) comment '网站导航分类表';

create table t_source
(
    id           bigint primary key comment '记录id',
    user_id      bigint       not null comment '用户id',
    url          varchar(256) not null comment 'url',
    object_key   varchar(512) comment 'OSS 对象路径',
    source_type  varchar(32)  not null default 'other' comment '资源类型',
    status       varchar(32)  not null default 'pending' comment '资源状态',
    delete_after datetime comment '允许物理删除时间',
    is_deleted   bool         not null default false comment '是否已删除(实现逻辑删除)',
    create_time  datetime     not null comment '创建时间',
    update_time  datetime     not null comment '更新时间',
    index idx_user_id_url (user_id, url),
    index idx_source_user_object_key (user_id, object_key),
    index idx_source_cleanup (status, delete_after, create_time)
) comment '资源表';

create table t_source_reference
(
    id             bigint primary key comment '主键',
    source_id      bigint      not null comment '资源 ID',
    owner_type     varchar(32) not null comment '业务对象类型',
    owner_id       bigint      not null comment '业务对象 ID',
    reference_type varchar(32) not null comment '引用类型',
    create_time    datetime    not null comment '创建时间',
    update_time    datetime    not null comment '更新时间',
    unique index uk_source_reference_owner (source_id, owner_type, owner_id, reference_type),
    index idx_source_reference_owner (owner_type, owner_id),
    index idx_source_reference_source (source_id)
) comment '资源引用表';

create table t_note_folder
(
    id              bigint primary key comment '记录id',
    user_id         bigint       not null comment '用户 ID',
    client_id       varchar(64)  not null comment '客户端幂等 ID',
    parent_id       bigint comment '父文件夹 ID',
    name            varchar(100) not null comment '文件夹名称',
    sort_order      int          not null default 0 comment '排序',
    is_deleted      bool         not null default false comment '是否在回收站',
    deleted_time    datetime comment '删除时间',
    deleted_root_id bigint comment '删除操作的根文件夹 ID',
    create_time     datetime     not null comment '创建时间',
    update_time     datetime     not null comment '更新时间',
    unique index uk_note_folder_user_parent_name (user_id, parent_id, name),
    unique index uk_note_folder_user_client (user_id, client_id),
    index idx_note_folder_user_tree (user_id, is_deleted, parent_id, sort_order, id),
    index fk_note_folder_parent_id (parent_id)
) comment '私人笔记文件夹表';

create table t_note_tag
(
    id          bigint primary key comment '记录id',
    user_id     bigint      not null comment '用户 ID',
    client_id   varchar(64) not null comment '客户端幂等 ID',
    name        varchar(50) not null comment '标签名称',
    create_time datetime    not null comment '创建时间',
    update_time datetime    not null comment '更新时间',
    unique index uk_note_tag_user_name (user_id, name),
    unique index uk_note_tag_user_client (user_id, client_id)
) comment '私人笔记标签表';

create table t_note
(
    id                   bigint primary key comment '记录id',
    user_id              bigint       not null comment '用户 ID',
    client_id            varchar(64)  not null comment '客户端幂等 ID',
    folder_id            bigint comment '文件夹 ID',
    title                varchar(100) not null default '无标题笔记' comment '标题',
    content              mediumtext   not null comment 'Markdown 内容',
    is_pinned            bool         not null default false comment '是否置顶',
    is_deleted           bool         not null default false comment '是否在回收站',
    deleted_time         datetime comment '删除时间',
    deleted_by_folder_id bigint comment '随文件夹删除的根文件夹 ID',
    create_time          datetime     not null comment '创建时间',
    update_time          datetime     not null comment '更新时间',
    unique index uk_note_user_client (user_id, client_id),
    index idx_note_user_list (user_id, is_deleted, is_pinned, update_time, id),
    index fk_note_folder_id (folder_id),
    index fk_note_deleted_by_folder_id (deleted_by_folder_id)
) comment '私人笔记表';

create table t_note_tag_relation
(
    id          bigint primary key comment '记录id',
    note_id     bigint   not null comment '笔记 ID',
    tag_id      bigint   not null comment '标签 ID',
    create_time datetime not null comment '创建时间',
    update_time datetime not null comment '更新时间',
    unique index uk_note_tag_relation_note_tag (note_id, tag_id),
    index fk_note_tag_relation_tag_id (tag_id)
) comment '私人笔记标签关联表';

create table t_note_history
(
    id          bigint primary key comment '记录id',
    note_id     bigint       not null comment '笔记 ID',
    user_id     bigint       not null comment '用户 ID',
    client_id   varchar(64)  not null comment '客户端幂等 ID',
    title       varchar(100) not null comment '历史标题',
    content     mediumtext   not null comment '历史 Markdown 内容',
    folder_id   bigint comment '历史文件夹 ID',
    tag_ids     json         not null comment '历史标签 ID 列表',
    create_time datetime     not null comment '创建时间',
    update_time datetime     not null comment '更新时间',
    unique index uk_note_history_user_client (user_id, client_id),
    index idx_note_history_note_time (note_id, create_time, id),
    index idx_note_history_user (user_id, note_id)
) comment '私人笔记历史版本表';

create table t_notice
(
    id          bigint primary key comment '记录id',
    user_id     bigint       not null comment '用户id',
    title       varchar(255) not null comment '标题',
    content     mediumtext   not null comment '内容',
    notice_type int          not null comment '消息类型 1: 系统 2: 评论 3:回复(评论) 4: @我 5: 点赞 6: 收藏 7: 关注',
    is_read     bool         not null default false comment '是否已读',
    detail      json         not null comment '详情',
    create_time datetime     not null comment '创建时间',
    update_time datetime     not null comment '更新时间',
    index idx_user_id_notice_type (user_id, notice_type)
) comment '通知消息表';

create table t_contact
(
    id           bigint primary key comment '记录id',
    user_id      bigint   not null comment '用户id',
    contact_id   bigint   not null comment '联系人id',
    contact_type int      not null comment '联系人类型 1: 用户 2: 群组',
    create_time  datetime not null comment '创建时间',
    update_time  datetime not null comment '更新时间',
    index idx_user_id_contact_type (user_id, contact_type)
) comment '联系人表';

create table t_conversation
(
    id              bigint primary key comment '记录id',
    user_id         bigint      not null comment '用户id',
    contact_id      bigint      not null comment '联系人id',
    contact_type    int         not null comment '联系人类型 1: 用户 2: 群组',
    conversation_id varchar(64) not null comment '会话id',
    unread_count    int         not null default 0 comment '未读消息数量',
    is_pinned       bool        not null default false comment '是否置顶',
    is_muted        bool        not null default false comment '是否静音',
    is_clear        bool        not null default false comment 'is_clear',
    last_clear_time datetime comment '上次清空时间',
    last_view_time  datetime comment '上次查看时间',
    create_time     datetime    not null comment '创建时间',
    update_time     datetime    not null comment '更新时间',
    index idx_user_id_is_clear (user_id, is_clear)
) comment '会话表';

create table t_chat_message
(
    id              bigint primary key comment '记录id',
    user_id         bigint         not null comment '用户id',
    contact_id      bigint         not null comment '联系人id',
    contact_type    int            not null comment '联系人类型 1: 用户 2: 群组',
    conversation_id varchar(64)    not null comment '会话id',
    content         varchar(10000) not null comment '消息内容',
    message_type    int            not null comment '消息类型 1: 系统 2: 文本 3:图片 4：语言 5:视频 6:文件 7:回复 8: @用户',
    attach          json           not null default (json_array()) comment '附件列表',
    read_list       json           not null comment '已读用户列表',
    delete_list     json           not null comment '已删除用户列表',
    create_time     datetime       not null comment '创建时间',
    update_time     datetime       not null comment '更新时间',
    index idx_user_id_conversation_id (user_id, conversation_id),
    index idx_conversation_id_create_time (conversation_id, create_time)
) comment '聊天消息表';

create table t_chat_group
(
    id          bigint primary key comment '记录id',
    user_id     bigint        not null comment '用户id',
    name        varchar(32)   not null comment '群名称',
    avatar      varchar(512)  not null comment '群头像',
    notice      varchar(1000) not null comment '群公告',
    description varchar(1000) not null comment '群描述',
    group_type  int           not null comment '群组类型 1: 私密 2: 公开',
    create_time datetime      not null comment '创建时间',
    update_time datetime      not null comment '更新时间',
    index idx_user_id (user_id)
) comment '群组表';

create table t_chat_group_member
(
    id          bigint primary key comment '记录id',
    group_id    bigint        not null comment '群id',
    user_id     bigint        not null comment '用户id',
    role        int           not null comment '成员角色 1:管理员 2:普通成员',
    join_type   int           not null comment '加入方式 1:搜索群 2:邀请',
    remark      varchar(1000) not null default '' comment '加入详情',
    is_muted    bool          not null default false comment '是否被禁言',
    create_time datetime      not null comment '创建时间',
    update_time datetime      not null comment '更新时间',
    index idx_group_id_user_id (group_id, user_id)
) comment '群成员表';

create table t_contact_apply_record
(
    id           bigint primary key comment '记录id',
    user_id      bigint       not null comment '用户id',
    contact_id   bigint       not null comment '联系人id',
    contact_type int          not null comment '联系人类型 1: 用户 2: 群组',
    content      varchar(500) not null comment '申请消息内容',
    status       int          not null comment '申请状态 1: 等待处理 2: 已同意 3: 已拒绝',
    create_time  datetime     not null comment '创建时间',
    update_time  datetime     not null comment '更新时间',
    index idx_user_id_contact_id (user_id, contact_id)
) comment '好友申请记录表';
