"""本地演示商品报价及 E07 模拟工具兼容入口。"""
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
import re
from uuid import uuid4

from SmartVoyage.services.storage import transaction
from SmartVoyage.mcp_server.mcp_order_server import order_train, order_flight, order_concert

from SmartVoyage.query_data.ticket_schema import TICKETS

EXAMPLE = "请按格式发送：模拟预订 航班 2026-02-04 CA1521 商务舱 2张。可追加 总价不超过6000元 或 仅晴天。"


def parse_order(text):
    # 整句匹配，拒绝未识别的限制、否定和多笔订单。
    m = re.fullmatch(r"(?:请)?(?:模拟)?预订\s*(航班|火车|演出)\s+(\d{4}-\d\d-\d\d)\s+"
                     r"(\S+)\s+(\S+)\s+([1-9]\d?)张(?:\s+总价不超过(\d{1,10}(?:\.\d{1,2})?)元)?"
                     r"(?:\s+(仅晴天))?[。！]?", text.strip())
    if not m:
        raise ValueError(EXAMPLE)
    kind, day, item, seat, count, cap, sunny = m.groups()
    try:
        date.fromisoformat(day)
    except ValueError:
        raise ValueError("请核对日期。")
    return dict(kind=kind, day=day, item=item, seat=seat, count=int(count), cap=cap, sunny=bool(sunny))


def product(cur, spec):
    schema = TICKETS[spec["kind"]]
    table, code, seat, stamp = schema.table, schema.item, schema.seat, schema.start
    concert = spec["kind"] == "演出"
    # 演出按场馆定位，交通按出发地和目的地显示。
    if concert:
        detail = f"{schema.location[0]} AS city,{schema.detail[0]} AS venue"
    else:
        origin, destination = schema.location
        detail = f"{destination} AS city,{origin} AS departure_city,{schema.detail[0]} AS arrival_time"
    cur.execute(f"SELECT id,{code} AS item,{seat} AS seat,{stamp} AS start_at,{detail},price,remaining_seats "
                f"FROM {table} WHERE {code}=%s AND {seat}=%s AND DATE({stamp})=%s LIMIT 2 FOR UPDATE",
                (spec["item"],spec["seat"],spec["day"]))
    rows = cur.fetchall()
    if len(rows) != 1:
        raise ValueError("未找到唯一匹配的样例商品，请核对日期、编号和票档。")
    r = rows[0]
    if r["remaining_seats"] < spec["count"]:
        raise ValueError("余票不足，请减少张数或重新查询。")
    total = r["price"] * spec["count"]
    if spec["cap"] and total > Decimal(spec["cap"]):
        raise ValueError("总价超过限制，未模拟预订。")
    if spec["sunny"]:
        cur.execute("SELECT text_day FROM weather_data WHERE city=%s AND fx_date=%s FOR UPDATE",
                    (r["city"],spec["day"]))
        skies = cur.fetchall()
        if len(skies) != 1 or skies[0]["text_day"] != "晴":
            raise ValueError("目的地当天未确认晴天，未模拟预订。")
    route = (r["city"]+" "+r["venue"] if concert else
             f'{r["departure_city"]} → {r["city"]}，到达 {r["arrival_time"]}')
    return dict(source=table, product_id=r["id"], item=r["item"], seat=r["seat"],
                route=route, venue=r.get("venue"), start=str(r["start_at"]),
                unit=str(r["price"]), total=str(total))


def issue(owner, text):
    spec = parse_order(text)
    with transaction() as cur:
        goods = product(cur, spec)
    # 每次重新报价产生新版本，刷新页面不会重置有效期。
    return dict(owner=owner, version=str(uuid4()), spec=spec, product=goods,
                expires=(datetime.now(timezone.utc)+timedelta(minutes=10)).isoformat())


def describe(q):
    s, p = q["spec"], q["product"]
    end = datetime.fromisoformat(q["expires"]).astimezone(timezone(timedelta(hours=8)))
    cond = (f' · 总价不超过{s["cap"]}元' if s["cap"] else "") + (" · 仅晴天" if s["sunny"] else "")
    return (f'【模拟报价】{s["kind"]} {p["item"]} {p["seat"]} · {p["start"]} · {p["route"]}\n\n'
            f'{p["unit"]} 元 × {s["count"]} 张 = {p["total"]} 元{cond}\n\n'
            f'本地样例 {p["source"]} #{p["product_id"]} · 北京时间 {end:%Y-%m-%d %H:%M:%S} 前有效。'
            '报价阶段不占库存，确认后仅预占本地演示库存。')


def settle(q, owner, decision):
    if owner != q["owner"] or decision["version"] != q["version"]:
        raise ValueError("报价身份或版本不匹配。")
    if decision["accept"] is not True:
        return "已拒绝报价，未模拟预订。"
    s, p = q["spec"], q["product"]
    with transaction() as cur:
        # 在同一短事务内重新读取商品，锁内只调用无外部副作用的本地模拟函数。
        if product(cur,s) != p:
            raise ValueError("价格或商品信息已变化，请重新报价。")
        if datetime.now(timezone.utc) >= datetime.fromisoformat(q["expires"]):
            raise ValueError("报价已过期，请重新报价。")
        if s["kind"] == "演出":
            return order_concert(s["day"],p["item"],p["venue"],p["seat"],s["count"])
        tool = order_train if s["kind"] == "火车" else order_flight
        return tool(s["day"],p["item"],p["seat"],s["count"])
