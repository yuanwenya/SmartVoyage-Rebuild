CREATE TABLE IF NOT EXISTS sv_events (
    seq BIGINT AUTO_INCREMENT PRIMARY KEY, -- 全表递增，同一运行的编号允许跳号
    run_id CHAR(36) NOT NULL,
    kind VARCHAR(16) NOT NULL,
    payload JSON NOT NULL,
    created_at DATETIME(6) NOT NULL,
    INDEX (run_id, seq), -- 按运行和游标续读
    FOREIGN KEY (run_id) REFERENCES sv_runs(id) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;
