-- 用户名统一转小写，数据库唯一索引处理并发注册。
CREATE TABLE IF NOT EXISTS sv_users (
    id CHAR(36) PRIMARY KEY,
    username VARCHAR(48) NOT NULL UNIQUE,
    password_hash VARCHAR(255) NOT NULL,
    created_at DATETIME(6) DEFAULT CURRENT_TIMESTAMP(6)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

-- 业务会话与登录令牌分开存放，退出登录后会话仍保留。
CREATE TABLE IF NOT EXISTS sv_sessions (
    id CHAR(36) PRIMARY KEY,
    user_id CHAR(36) NOT NULL,
    title VARCHAR(100) NOT NULL,
    created_at DATETIME(6) DEFAULT CURRENT_TIMESTAMP(6),
    INDEX (user_id,created_at),
    FOREIGN KEY (user_id) REFERENCES sv_users(id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

-- 通过 session_id 追溯用户归属，同一会话只允许一轮处于活动状态。
CREATE TABLE IF NOT EXISTS sv_runs (
    id CHAR(36) PRIMARY KEY,
    session_id CHAR(36) NOT NULL,
    status ENUM('queued','running','completed','partial','failed','input_required') NOT NULL,
    agents JSON NOT NULL,
    created_at DATETIME(6) DEFAULT CURRENT_TIMESTAMP(6),
    INDEX (session_id,status),
    FOREIGN KEY (session_id) REFERENCES sv_sessions(id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

-- 自增编号确定消息顺序，唯一约束防止同一轮重复写入。
CREATE TABLE IF NOT EXISTS sv_messages (
    id BIGINT AUTO_INCREMENT PRIMARY KEY,
    run_id CHAR(36) NOT NULL,
    role ENUM('user','assistant') NOT NULL,
    content MEDIUMTEXT NOT NULL,
    created_at DATETIME(6) DEFAULT CURRENT_TIMESTAMP(6),
    UNIQUE (run_id,role),
    FOREIGN KEY (run_id) REFERENCES sv_runs(id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;
