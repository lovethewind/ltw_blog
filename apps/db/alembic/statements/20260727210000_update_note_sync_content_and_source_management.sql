-- Alembic 笔记同步与资源引用合并迁移。
USE ltw_db;

-- 为笔记、文件夹和标签补充桌面端同步幂等 ID。
ALTER TABLE t_note
    ADD COLUMN client_id VARCHAR(64) NULL COMMENT '客户端幂等 ID' AFTER user_id;
UPDATE t_note SET client_id = CONCAT('server-', id) WHERE client_id IS NULL;
ALTER TABLE t_note
    MODIFY COLUMN client_id VARCHAR(64) NOT NULL COMMENT '客户端幂等 ID',
    ADD UNIQUE KEY uk_note_user_client (user_id, client_id);

ALTER TABLE t_note_folder
    ADD COLUMN client_id VARCHAR(64) NULL COMMENT '客户端幂等 ID' AFTER user_id;
UPDATE t_note_folder SET client_id = CONCAT('server-', id) WHERE client_id IS NULL;
ALTER TABLE t_note_folder
    MODIFY COLUMN client_id VARCHAR(64) NOT NULL COMMENT '客户端幂等 ID',
    ADD UNIQUE KEY uk_note_folder_user_client (user_id, client_id);

ALTER TABLE t_note_tag
    ADD COLUMN client_id VARCHAR(64) NULL COMMENT '客户端幂等 ID' AFTER user_id;
UPDATE t_note_tag SET client_id = CONCAT('server-', id) WHERE client_id IS NULL;
ALTER TABLE t_note_tag
    MODIFY COLUMN client_id VARCHAR(64) NOT NULL COMMENT '客户端幂等 ID',
    ADD UNIQUE KEY uk_note_tag_user_client (user_id, client_id);

-- 为历史版本补充桌面端同步幂等 ID。
ALTER TABLE t_note_history
    ADD COLUMN client_id VARCHAR(64) NULL COMMENT '客户端幂等 ID' AFTER user_id;
UPDATE t_note_history SET client_id = CONCAT('server-history-', id) WHERE client_id IS NULL;
ALTER TABLE t_note_history
    MODIFY COLUMN client_id VARCHAR(64) NOT NULL COMMENT '客户端幂等 ID',
    ADD UNIQUE KEY uk_note_history_user_client (user_id, client_id);

-- 将笔记正文和历史正文扩容至最大约 16 MiB。
ALTER TABLE t_note
    MODIFY COLUMN content MEDIUMTEXT NOT NULL COMMENT 'Markdown 内容';

ALTER TABLE t_note_history
    MODIFY COLUMN content MEDIUMTEXT NOT NULL COMMENT '历史 Markdown 内容';

-- 扩展资源状态，并为历史资源初始化状态。
ALTER TABLE t_source
    ADD COLUMN object_key VARCHAR(512) NULL COMMENT 'OSS 对象路径' AFTER url,
    ADD COLUMN source_type VARCHAR(32) NOT NULL DEFAULT 'other' COMMENT '资源类型' AFTER object_key,
    ADD COLUMN status VARCHAR(32) NOT NULL DEFAULT 'pending' COMMENT '资源状态' AFTER source_type,
    ADD COLUMN delete_after DATETIME NULL COMMENT '允许物理删除时间' AFTER status,
    ADD INDEX idx_source_user_object_key (user_id, object_key),
    ADD INDEX idx_source_cleanup (status, delete_after, create_time);

UPDATE t_source
SET status = CASE WHEN is_deleted = 1 THEN 'pending_delete' ELSE 'active' END,
    delete_after = CASE WHEN is_deleted = 1 THEN DATE_ADD(NOW(), INTERVAL 7 DAY) ELSE NULL END;

-- 建立资源与业务对象的引用关系。
CREATE TABLE t_source_reference (
    id BIGINT NOT NULL COMMENT '主键',
    source_id BIGINT NOT NULL COMMENT '资源 ID',
    owner_type VARCHAR(32) NOT NULL COMMENT '业务对象类型',
    owner_id BIGINT NOT NULL COMMENT '业务对象 ID',
    reference_type VARCHAR(32) NOT NULL COMMENT '引用类型',
    create_time DATETIME NOT NULL COMMENT '创建时间',
    update_time DATETIME NOT NULL COMMENT '更新时间',
    PRIMARY KEY (id),
    UNIQUE KEY uk_source_reference_owner (source_id, owner_type, owner_id, reference_type),
    KEY idx_source_reference_owner (owner_type, owner_id),
    KEY idx_source_reference_source (source_id)
) COMMENT = '资源引用表';
