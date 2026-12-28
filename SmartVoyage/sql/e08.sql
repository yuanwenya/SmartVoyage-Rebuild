-- 余票沿用三张票务表的 remaining_seats，避免维护两份可售库存。
CREATE TABLE IF NOT EXISTS sv_orders (
    id CHAR(36) PRIMARY KEY,
    user_id CHAR(36) NOT NULL,
    run_id CHAR(36) NOT NULL UNIQUE,
    quote_version CHAR(36) NOT NULL,
    total DECIMAL(12,2) NOT NULL,
    status ENUM('reserved','cancelled') NOT NULL,
    created_at DATETIME(6) NOT NULL,
    expires_at DATETIME(6) NOT NULL,
    INDEX (user_id, created_at)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

CREATE TABLE IF NOT EXISTS sv_order_items (
    order_id CHAR(36) PRIMARY KEY,
    kind VARCHAR(16) NOT NULL,
    product_id INT NOT NULL,
    description VARCHAR(255) NOT NULL,
    seat VARCHAR(50) NOT NULL,
    quantity INT NOT NULL,
    unit_price DECIMAL(10,2) NOT NULL,
    FOREIGN KEY (order_id) REFERENCES sv_orders(id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

CREATE TABLE IF NOT EXISTS sv_reservations (
    order_id CHAR(36) PRIMARY KEY,
    status ENUM('held','released') NOT NULL,
    FOREIGN KEY (order_id) REFERENCES sv_orders(id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

CREATE TABLE IF NOT EXISTS sv_order_requests (
    run_id CHAR(36) PRIMARY KEY,
    order_id CHAR(36) NOT NULL UNIQUE,
    FOREIGN KEY (order_id) REFERENCES sv_orders(id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;
