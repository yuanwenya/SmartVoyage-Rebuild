"""商户支付流水、回调状态机和退款补偿。"""
from uuid import uuid4
from SmartVoyage.deployment.trace import event as log_event

from SmartVoyage.orders import repository
from SmartVoyage.services.storage import transaction
from .provider import Provider
from .sandbox import MERCHANT


def payment(cur, oid, lock=True):
    sql = "SELECT * FROM sv_payments WHERE order_id=%s"
    cur.execute(sql + (" FOR UPDATE" if lock else ""),(oid,))
    return cur.fetchone()


def start(uid, oid):
    with transaction() as cur:
        order = repository.by_id(cur,uid,oid,lock=True)
        if not order:
            return None
        # 已锁订单，同一订单不会并行开户。读取缺失键时避免不必要的间隙锁。
        existing = payment(cur,oid,lock=False)
        if existing:
            return existing
        if not repository.expired(cur,oid) and order["status"] == "reserved":
            cur.execute("INSERT INTO sv_payments(id,order_id,amount_cents,merchant,status) "
                        "VALUES(%s,%s,%s,%s,'pending')",(str(uuid4()),oid,int(order["total"]*100),MERCHANT))
            return payment(cur,oid)
        raise ValueError("订单已关闭或到期")


def request_refund(uid, oid):
    with transaction() as cur:
        order = repository.by_id(cur,uid,oid,lock=True)
        if not order:
            return None
        pay = payment(cur,oid)
        if not pay or pay["status"] not in ("paid","refund_pending","refunded"):
            raise ValueError("订单没有可退流水")
        if pay["status"] == "paid":
            cur.execute("UPDATE sv_payments SET status='refund_pending',retry_at=UTC_TIMESTAMP(6) WHERE id=%s",
                        (pay["id"],))
        return payment(cur,oid)


def callback(body, signature, provider: Provider):
    event = provider.verify(body,signature)
    with transaction() as cur:
        cur.execute("SELECT p.order_id,o.user_id FROM sv_payments p JOIN sv_orders o ON o.id=p.order_id "
                    "WHERE p.id=%s",(event.payment_id,))
        target = cur.fetchone()
        if not target:
            raise ValueError("未知支付流水")
        oid = target["order_id"]
        order = repository.by_id(cur,target["user_id"],oid,lock=True)
        pay = payment(cur,oid)

        # 校验通过才登记事件，篡改金额不能占用合法事件的去重键。
        if event.merchant != pay["merchant"] or event.currency != "CNY" or event.amount_cents != pay["amount_cents"]:
            raise ValueError("商户、币种或金额不匹配")
        if pay["provider_id"]:
            if pay["provider_id"] != event.event_id:
                raise ValueError("收款流水不匹配")
            return pay

        if pay["status"] != "pending":
            raise ValueError("支付状态不允许收款")
        expired = repository.expired(cur,oid) if order["status"]=="reserved" else None
        if expired:
            repository.release(cur,expired)
        closed = expired is not None or order["status"] != "reserved"
        state = "refund_pending" if closed else "paid"
        if not closed:
            cur.execute("UPDATE sv_orders SET status='paid' WHERE id=%s",(oid,))
        cur.execute("UPDATE sv_payments SET status=%s,provider_id=%s,retry_at=UTC_TIMESTAMP(6) WHERE id=%s",
                    (state,event.event_id,pay["id"]))
        cur.execute("INSERT INTO sv_payment_callbacks(event_id,payment_id) VALUES(%s,%s)",
                    (event.event_id,pay["id"]))
        log_event("payment.callback_recorded", order_id=oid, payment_id=pay["id"], run_id=order["run_id"])
        return payment(cur,oid)


def refund_once(provider: Provider):
    # 领取到期任务时不持锁调用供应商。多进程重试由供应商退款幂等保护。
    with transaction() as cur:
        cur.execute("SELECT p.*,o.user_id FROM sv_payments p JOIN sv_orders o ON o.id=p.order_id "
                    "WHERE p.status='refund_pending' AND p.retry_at<=UTC_TIMESTAMP(6) "
                    "ORDER BY p.retry_at,p.id LIMIT 1")
        job = cur.fetchone()
    if not job:
        return False
    try:
        ref = provider.refund(job["id"],job["provider_id"],job["amount_cents"])
    except Exception:
        with transaction() as cur:
            cur.execute("UPDATE sv_payments SET refund_attempts=refund_attempts+1,"
                        "retry_at=UTC_TIMESTAMP(6)+INTERVAL 15 SECOND "
                        "WHERE id=%s AND status='refund_pending'", (job["id"],))
        return True
    with transaction() as cur:
        order = repository.by_id(cur,job["user_id"],job["order_id"],lock=True)
        current = payment(cur,job["order_id"])
        if current["status"] == "refund_pending":
            if order["status"] == "paid":
                repository.release(cur,order)
            cur.execute("UPDATE sv_payments SET status='refunded',refund_id=%s,"
                        "refund_attempts=refund_attempts+1,retry_at=NULL WHERE id=%s",(ref,job["id"]))
    log_event("payment.refund_recorded", order_id=job["order_id"], payment_id=job["id"], run_id=order["run_id"])
    return True


def reconcile(provider: Provider):
    with transaction() as cur:
        cur.execute("SELECT * FROM sv_payments ORDER BY id")
        payments = cur.fetchall()
    for pay in payments:
        remote = provider.lookup(pay["id"])
        if not remote:
            issue = "缺供应商流水" if pay["status"] != "pending" else None
        elif remote["merchant"] != pay["merchant"] or remote["amount_cents"] != pay["amount_cents"]:
            issue = "商户或金额不符"
        elif pay["status"] == "pending":
            issue = "供应商已收款，商户待补回调"
        elif remote["provider_id"] != pay["provider_id"]:
            issue = "支付流水号不符"
        elif remote["refund_id"] != pay["refund_id"]:
            issue = "退款流水不同步"
        else:
            issue = None
        if issue:
            yield {"payment_id":pay["id"],"order_id":pay["order_id"],"issue":issue}
