"""R05 票务 MCP：保留 SQL 入口，同时提供结构化实时查询。"""
import json
import hashlib
from redis.exceptions import RedisError
from SmartVoyage.services.storage import cache
import re
from datetime import date

from mcp.server.fastmcp import FastMCP

from SmartVoyage.create_logger import logger
from SmartVoyage.utils.errors import failure
from SmartVoyage.query_data.query1 import TicketService
from SmartVoyage.utils.format import DateEncoder

# 表名、返回字段和允许过滤的字段全由程序决定。
ROUTE = "departure_city arrival_city departure_time"
FIELDS = {
    "flight_tickets": ROUTE + " flight_number cabin_type",
    "train_tickets": ROUTE + " train_number seat_type",
    "concert_tickets": "city artist start_time ticket_type",
}
EXTRA = {"concert_tickets": "venue end_time"}
service = TicketService()


def build_query(sql):
    # 只识别三张表、等值条件和 AND。绝不把原字符串交给游标。
    m = re.fullmatch(r"\s*SELECT\s+([\w*,\s]+?)\s+FROM\s+(\w+)\s+WHERE\s+(.+?)\s*;?\s*",
                     sql, re.I | re.S)
    if not m or m[2].lower() not in FIELDS:
        raise ValueError("请使用单表 SELECT 并提供查询条件。")
    table = m[2].lower()
    allowed = FIELDS[table].split()
    columns = ["id", *allowed, *EXTRA.get(table, "arrival_time").split(), "price", "remaining_seats"]
    if m[1].strip() != "*" and not all(c.strip().lower() in columns for c in m[1].split(",")):
        raise ValueError("不支持该返回字段。")

    filters = {}
    for term in re.split(r"\s+AND\s+", m[3], flags=re.I):
        # 捕获组分别是 DATE 内的列、普通列、引号和具体值。
        item = re.fullmatch(r"""(?:DATE\s*\(\s*(\w+)\s*\)|(\w+))\s*=\s*(['"])([^'"]+)\3""",
                            term, re.I)
        if not item:
            raise ValueError("仅接受 AND 连接的等值条件。")
        key = (item[1] or item[2]).lower()
        value = item[4].strip()
        if key not in allowed or key in filters or not value:
            raise ValueError("条件字段不合法、为空或重复。")
        if bool(item[1]) != key.endswith("_time"):
            raise ValueError("日期请使用 DATE(时间字段)。")
        if item[1]:
            value = date.fromisoformat(value).isoformat()
        # 原有白名单校验字段，这里继续校验实际值。
        if len(value) > 100 or any(ord(ch) < 32 for ch in value):
            raise ValueError("查询字段过长或含控制字符")
        if key.endswith("_number") and not re.fullmatch(r"[A-Za-z0-9]{1,16}", value):
            raise ValueError("航班号或车次格式错误")
        if key.endswith("city") and not re.fullmatch(r"[一-鿿]{1,50}", value):
            raise ValueError("城市格式错误")
        filters[key] = value

    required = {"city", "artist", "start_time"} if table == "concert_tickets" else set(ROUTE.split())
    number = table.split("_")[0] + "_number"
    if not required <= filters.keys() and number not in filters:
        raise ValueError("请补充出发地、目的地和日期，或演出城市、艺人和日期。")
    if table == "train_tickets" and number in filters and set(ROUTE.split()) & filters.keys():
        raise ValueError("按车次查样例时请勿混用实时区间条件。")
    where = [f"DATE({k}) = %s" if k.endswith("_time") else f"{k} = %s" for k in filters]
    statement = f"SELECT {', '.join(columns)} FROM {table} WHERE " + " AND ".join(where)
    return table, filters, statement, tuple(filters.values())


def local_query(statement, params):
    payload = json.loads(service.execute_query(statement, params))
    payload.setdefault("source", "本地MySQL样例")  # 保留数据库报告的故障来源。
    return json.dumps(payload, cls=DateEncoder, ensure_ascii=False)


def _extract_train_query_params(table, filters):
    if table != "train_tickets" or not set(ROUTE.split()) <= filters.keys():
        return None
    return dict(from_city=filters["departure_city"], to_city=filters["arrival_city"],
                train_date=filters["departure_time"], seat_type=filters.get("seat_type", ""))


def query_realtime_tickets(from_city: str, to_city: str, train_date: str, seat_type: str = "") -> str:
    from SmartVoyage.query_data.realtime_train_service import RealtimeTrainTicketService, SEAT_FIELD_MAP
    if not (all(re.fullmatch(r"[一-鿿]{1,50}", city) for city in (from_city, to_city))
            and from_city != to_city and (not seat_type or seat_type in SEAT_FIELD_MAP.values())):
        return json.dumps(failure("INVALID_QUERY_PARAMETER", "请核对出发站、到达站和席别", "ticket_mcp", correctable=True))
    try:
        train_date = date.fromisoformat(train_date).isoformat()
    except ValueError:
        return json.dumps(failure("INVALID_QUERY_PARAMETER", "请提供有效日期", "ticket_mcp", correctable=True))
    args = (from_city, to_city, train_date, seat_type)
    key = "sv:rail:" + hashlib.sha256(json.dumps(args).encode()).hexdigest()  # 仅缓存公共车次信息。
    try:
        hit = cache.get(key)
        if hit:
            return hit
    except RedisError:
        pass  # 公共查询可降级，登录认证不可绕过 Redis。
    client = RealtimeTrainTicketService()
    try:
        result = client.query(*args)
        if json.loads(result).get("status") == "success":
            try:
                cache.set(key, result, ex=30)  # 不缓存故障、无票结果或订单。到期重新查询。
            except RedisError:
                pass
        return result
    finally:
        client.session.close()


def query_tickets(sql: str) -> str:
    try:
        table, filters, statement, params = build_query(sql)
        train = _extract_train_query_params(table, filters)
        if train:
            logger.info("按区间和日期转实时查询")
            return query_realtime_tickets(**train)
        logger.info("本地查询 %s", table)
        return local_query(statement, params)
    except ValueError as exc:
        return json.dumps(failure("INVALID_QUERY_PARAMETER", str(exc), "ticket_mcp", correctable=True), ensure_ascii=False, cls=DateEncoder)


def create_ticket_mcp_server():
    server = FastMCP(name="TicketTools", instructions="只读票务查询",
                     stateless_http=True, json_response=True, host="127.0.0.1", port=8001, log_level="ERROR")
    server.tool(name="query_tickets", description="输入单表 SELECT，查本地机票、演出、车次样例。完整火车区间和日期转实时。")(query_tickets)
    server.tool(name="query_realtime_tickets", description="查实时火车票。明确站名、YYYY-MM-DD、可选席别。")(query_realtime_tickets)
    logger.info("%s %s http://127.0.0.1:8001/mcp", server.name, server.instructions)
    return server


if __name__ == "__main__":
    create_ticket_mcp_server().run(transport="streamable-http")
