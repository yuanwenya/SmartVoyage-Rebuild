CREATE TABLE IF NOT EXISTS sv_payments (
    id CHAR(36) PRIMARY KEY,
    order_id CHAR(36) NOT NULL UNIQUE,
    amount_cents BIGINT NOT NULL,
    merchant VARCHAR(64) NOT NULL,
    status ENUM('pending','paid','refund_pending','refunded') NOT NULL,
    provider_id CHAR(36) NULL UNIQUE,
    refund_id CHAR(36) NULL,
    refund_attempts INT NOT NULL DEFAULT 0,
    retry_at DATETIME(6) NULL,
    INDEX refunds_due (status,retry_at),
    FOREIGN KEY (order_id) REFERENCES sv_orders(id) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

-- 沙箱供应商独立账本。用独立事务模拟外部支付先提交、商户随后收到通知。
CREATE TABLE IF NOT EXISTS sv_sandbox_ledger (
    payment_id CHAR(36) PRIMARY KEY,
    provider_id CHAR(36) NOT NULL UNIQUE,
    amount_cents BIGINT NOT NULL,
    merchant VARCHAR(64) NOT NULL,
    refund_id CHAR(36) NULL UNIQUE,
    FOREIGN KEY (payment_id) REFERENCES sv_payments(id) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

CREATE TABLE IF NOT EXISTS sv_payment_callbacks (
    event_id CHAR(36) PRIMARY KEY,
    payment_id CHAR(36) NOT NULL,
    FOREIGN KEY (payment_id) REFERENCES sv_payments(id) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;
