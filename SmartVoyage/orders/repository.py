"""E08 SQL 操作使用调用方的事务，不自行提交。"""
from pathlib import Path
from mysql.connector import Error

from SmartVoyage.query_data.ticket_schema import TICKETS
from SmartVoyage.services.storage import transaction


def setup():
    sql_dir = Path(__file__).parents[1] / "sql"
    with transaction() as cur:
        for name in ("e08.sql", "e09.sql", "e10.sql"):
            for statement in (sql_dir / name).read_text("utf8").split(";"):
                if statement.strip():
                    cur.execute(statement)
        cur.execute("SELECT COLUMN_TYPE FROM information_schema.COLUMNS "
                    "WHERE TABLE_SCHEMA=DATABASE() AND TABLE_NAME='sv_orders' AND COLUMN_NAME='status'")
        if "'paid'" not in cur.fetchone()["COLUMN_TYPE"]:
            cur.execute("ALTER TABLE sv_orders MODIFY status ENUM('reserved','cancelled','paid') NOT NULL")
        cur.execute("SELECT 1 FROM information_schema.STATISTICS "
                    "WHERE TABLE_SCHEMA=DATABASE() AND TABLE_NAME='sv_orders' "
                    "AND INDEX_NAME='orders_due' LIMIT 1")
        if not cur.fetchone():
            try:
                cur.execute("CREATE INDEX orders_due ON sv_orders(status,expires_at,id)")
            except Error as exc:
                # 同时启动的另一进程可能已完成同一迁移。
                if exc.errno != 1061:
                    raise


DETAIL = (
    "SELECT o.id,o.status,o.total,o.quote_version,o.expires_at,o.run_id,"
    "i.kind,i.product_id,i.description,i.seat,i.quantity,i.unit_price "
    "FROM sv_orders o JOIN sv_order_items i ON i.order_id=o.id "
)


def by_run(cur, uid, rid):
    # 调用方锁住运行行后，同一请求已经串行。查询缺失幂等键时避免加间隙锁。
    cur.execute(DETAIL + "JOIN sv_order_requests k ON k.order_id=o.id "
                "WHERE k.run_id=%s AND o.user_id=%s", (rid, uid))
    return cur.fetchone()


def recent(cur, uid):
    detail = DETAIL.replace("SELECT o.id,", "SELECT p.status AS payment_status,p.refund_id,o.id,",1)
    cur.execute(detail + "LEFT JOIN sv_payments p ON p.order_id=o.id "
                "WHERE o.user_id=%s ORDER BY o.created_at DESC LIMIT 20", (uid,))
    return cur.fetchall()


def by_id(cur, uid, oid, lock=False):
    cur.execute(DETAIL + "WHERE o.id=%s AND o.user_id=%s" + (" FOR UPDATE" if lock else ""),
                (oid, uid))
    return cur.fetchone()


def expired(cur, oid):
    # 使用与订单 expires_at 相同的 MySQL UTC 时钟。
    cur.execute(DETAIL + "WHERE o.id=%s AND o.status='reserved' "
                "AND o.expires_at <= UTC_TIMESTAMP(6) FOR UPDATE", (oid,))
    return cur.fetchone()


def event(cur, oid, kind):
    cur.execute("INSERT INTO sv_order_outbox(order_id,kind) VALUES(%s,%s)", (oid,kind))


def take(cur, kind, product_id, count):
    table = TICKETS[kind].table
    cur.execute(f"UPDATE {table} SET remaining_seats=remaining_seats-%s "
                "WHERE id=%s AND remaining_seats >= %s", (count,product_id,count))
    if cur.rowcount != 1:
        raise ValueError("余票不足，请重新报价。")


def put_back(cur, kind, product_id, count):
    table = TICKETS[kind].table
    cur.execute(f"UPDATE {table} SET remaining_seats=remaining_seats+%s "
                "WHERE id=%s AND remaining_seats+%s <= total_seats", (count,product_id,count))
    if cur.rowcount != 1:
        raise RuntimeError("库存校验失败，取消已回滚")


def insert(cur, uid, rid, oid, version, spec, goods):
    cur.execute("INSERT INTO sv_orders(id,user_id,run_id,quote_version,total,status,created_at,expires_at) "
                "VALUES(%s,%s,%s,%s,%s,'reserved',UTC_TIMESTAMP(6),UTC_TIMESTAMP(6)+INTERVAL 15 MINUTE)",
                (oid,uid,rid,version,goods["total"]))
    cur.execute("INSERT INTO sv_order_items(order_id,kind,product_id,description,seat,quantity,unit_price) "
                "VALUES(%s,%s,%s,%s,%s,%s,%s)",
                (oid,spec["kind"],goods["product_id"],goods["item"],goods["seat"],spec["count"],goods["unit"]))
    cur.execute("INSERT INTO sv_reservations(order_id,status) VALUES(%s,'held')", (oid,))
    cur.execute("INSERT INTO sv_order_requests(run_id,order_id) VALUES(%s,%s)", (rid,oid))
    event(cur,oid,"reserved")


def release(cur, order):
    cur.execute("UPDATE sv_reservations SET status='released' WHERE order_id=%s AND status='held'",
                (order["id"],))
    if cur.rowcount != 1:
        raise RuntimeError("预占状态不一致，取消已回滚")
    put_back(cur,order["kind"],order["product_id"],order["quantity"])
    cur.execute("UPDATE sv_orders SET status='cancelled' WHERE id=%s", (order["id"],))
    event(cur,order["id"],"cancelled")


if __name__ == "__main__":
    setup()
