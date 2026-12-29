CREATE TABLE IF NOT EXISTS sv_order_outbox (
    id BIGINT AUTO_INCREMENT PRIMARY KEY,
    order_id CHAR(36) NOT NULL,
    kind ENUM('reserved','cancelled','expire') NOT NULL,
    created_at DATETIME(6) NOT NULL DEFAULT CURRENT_TIMESTAMP(6),
    published_at DATETIME(6) NULL,
    UNIQUE KEY unique_order_event (order_id,kind),
    INDEX outbox_pending (published_at,id),
    FOREIGN KEY (order_id) REFERENCES sv_orders(id) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

CREATE TABLE IF NOT EXISTS sv_order_consumed (
    event_id BIGINT PRIMARY KEY,
    consumed_at DATETIME(6) NOT NULL DEFAULT CURRENT_TIMESTAMP(6),
    FOREIGN KEY (event_id) REFERENCES sv_order_outbox(id) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;
