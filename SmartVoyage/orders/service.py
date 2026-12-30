"""确认后预占演示库存，取消时释放库存。"""
from SmartVoyage.deployment.trace import event
from datetime import datetime, timezone
from uuid import uuid4

from SmartVoyage.orders import quotes, repository
from SmartVoyage.services.storage import transaction


def reserve(uid, rid, quote, decision):
    if uid != quote["owner"] or decision["version"] != quote["version"] or decision["accept"] is not True:
        raise ValueError("报价身份、版本或决定不匹配。")
    spec, original = quote["spec"], quote["product"]
    with transaction() as cur:
        # 同一运行的确认串行化，同时核验会话归属。
        cur.execute("SELECT r.id FROM sv_runs r JOIN sv_sessions s ON s.id=r.session_id "
                    "WHERE r.id=%s AND s.user_id=%s FOR UPDATE", (rid,uid))
        if not cur.fetchone():
            raise ValueError("运行不存在。")
        existing = repository.by_run(cur,uid,rid)
        if existing:
            if existing["quote_version"] != quote["version"]:
                raise ValueError("原订单的报价版本不匹配。")
            return existing
        goods = quotes.product(cur,spec)  # 加锁并复核天气、余票、价格上限。
        if goods != original:
            raise ValueError("价格或商品信息已变化，请重新报价。")
        if datetime.now(timezone.utc) >= datetime.fromisoformat(quote["expires"]):
            raise ValueError("报价已过期，请重新报价。")
        oid = str(uuid4())
        repository.take(cur,spec["kind"],goods["product_id"],spec["count"])
        repository.insert(cur,uid,rid,oid,quote["version"],spec,goods)
        order = repository.by_id(cur,uid,oid)
    event("order.created", order_id=oid, run_id=rid)
    return order


def cancel(uid, oid):
    with transaction() as cur:
        order = repository.by_id(cur,uid,oid,lock=True)
        if order and order["status"] == "reserved":
            repository.release(cur,order)
            order["status"] = "cancelled"
        return order


def get(uid, oid):
    with transaction() as cur:
        return repository.by_id(cur,uid,oid)


def for_run(uid, rid):
    with transaction() as cur:
        return repository.by_run(cur,uid,rid)


def recent(uid):
    with transaction() as cur:
        return repository.recent(cur,uid)


def receipt(order):
    status = "库存已释放" if order["status"] == "cancelled" else "库存已预占"
    return (f'【演示订单】{order["id"]}，{order["description"]} {order["seat"]} '
            f'{order["quantity"]} 张，合计 {order["total"]} 元。'
            f'{status}，未付款、未出票。')
