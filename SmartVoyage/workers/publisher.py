"""事务发件箱扫描与 RabbitMQ 投递。"""
import pika

from SmartVoyage.services.storage import transaction
from .broker import QUEUE


def scan_due(limit=20):
    with transaction() as cur:
        # 多次扫描同一订单时，唯一键保留同一个到期事件。
        cur.execute("INSERT INTO sv_order_outbox(order_id,kind) "
                    "SELECT o.id,'expire' FROM sv_orders o WHERE o.status='reserved' "
                    "AND o.expires_at<=UTC_TIMESTAMP(6) "
                    "AND NOT EXISTS (SELECT 1 FROM sv_order_outbox e "
                    "                WHERE e.order_id=o.id AND e.kind='expire') "
                    "ORDER BY o.expires_at,o.id LIMIT %s "
                    "ON DUPLICATE KEY UPDATE id=sv_order_outbox.id", (limit,))
        return cur.rowcount


def publish_one(ch):
    with transaction() as cur:
        cur.execute("SELECT id FROM sv_order_outbox WHERE published_at IS NULL "
                    "ORDER BY id LIMIT 1 FOR UPDATE SKIP LOCKED")
        row = cur.fetchone()
        if not row:
            return False
        key = str(row["id"])
        # 消息只携带事件号，消费端以 MySQL 中的事件作为事实来源。
        ch.basic_publish(
            exchange="", routing_key=QUEUE, body=key.encode("ascii"), mandatory=True,
            properties=pika.BasicProperties(delivery_mode=2, message_id=key),
        )
        cur.execute("UPDATE sv_order_outbox SET published_at=UTC_TIMESTAMP(6) WHERE id=%s", (row["id"],))
        return True
