"""收件记录、到期释放与 ACK 的事务顺序。"""
from SmartVoyage.orders import repository
from SmartVoyage.services.storage import transaction
from .broker import QUEUE


def handle(event_id):
    with transaction() as cur:
        # 锁住已存在的事件行，使同一事件的重复投递串行。
        cur.execute("SELECT order_id,kind FROM sv_order_outbox WHERE id=%s FOR UPDATE", (event_id,))
        event = cur.fetchone()
        if not event:
            return False
        cur.execute("SELECT 1 ok FROM sv_order_consumed WHERE event_id=%s", (event_id,))
        if cur.fetchone():
            return True
        if event["kind"] == "expire":
            # 自动到期与手工取消共用订单行锁与释放方法。
            order = repository.expired(cur,event["order_id"])
            if order:
                repository.release(cur,order)
        cur.execute("INSERT INTO sv_order_consumed(event_id) VALUES(%s)", (event_id,))
        return True


def consume_one(ch):
    method, properties, body = ch.basic_get(queue=QUEUE, auto_ack=False)
    if method is None:
        return False
    if not body.isdigit() or len(body) > 19:
        ch.basic_reject(method.delivery_tag,requeue=False)
        return True
    try:
        found = handle(int(body))
    except Exception:
        # 数据库失败时保持消息可重试，主循环稍后重连。
        ch.basic_nack(method.delivery_tag,requeue=True)
        raise
    if found:
        ch.basic_ack(method.delivery_tag)
    else:
        ch.basic_reject(method.delivery_tag,requeue=False)
    return True
