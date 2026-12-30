import os
from SmartVoyage.deployment.trace import tool_received
"""R06 纯模拟工具。无购票接口、支付、订单写入或库存变更。"""
from datetime import date

from mcp.server.fastmcp import FastMCP

from SmartVoyage.create_logger import logger


order_mcp = FastMCP(
    name="OrderTools", instructions="仅模拟订票，不实际出票或扣款。",
    stateless_http=True, json_response=True, host=os.getenv("SV_BIND_HOST", "127.0.0.1"), port=8003, log_level="ERROR",
)


def simulate(kind, day, item, seat, number):
    # 三个工具共享日期、票种信息和张数校验。
    if date.fromisoformat(day).isoformat() != day:
        raise ValueError("请使用 YYYY-MM-DD 日期")
    if not item.strip() or not seat.strip() or number <= 0:
        raise ValueError("请提供有效票务信息和正整数张数")
    result = f"【模拟】{kind}预订成功：{day} {item} {seat} {number}张。未实际出票、扣款或扣减库存。"
    logger.info("模拟订单工具返回")
    return result


@order_mcp.tool(name="order_train", description="模拟预订火车票，需出发日期、车次、席别和张数。")
def order_train(departure_date: str, train_number: str, seat_type: str, number: int) -> str:
    tool_received(order_mcp)
    return simulate("火车票", departure_date, train_number, seat_type, number)


@order_mcp.tool(name="order_flight", description="模拟预订飞机票，seat_type 填舱位。")
def order_flight(departure_date: str, flight_number: str, seat_type: str, number: int) -> str:
    tool_received(order_mcp)
    return simulate("飞机票", departure_date, flight_number, seat_type, number)


@order_mcp.tool(name="order_concert", description="模拟预订演出票，需演出日期、艺人、场馆、票档和张数。")
def order_concert(start_date: str, artist: str, venue: str, seat_type: str, number: int) -> str:
    tool_received(order_mcp)
    # 上游 aritist 拼写与 R05 的 artist 不一致，这里统一为 artist。
    if not artist.strip() or not venue.strip():
        raise ValueError("缺少艺人或场馆")
    return simulate("演出票", start_date, f"{artist} {venue}", seat_type, number)


def create_order_mcp_server():
    logger.info("%s %s http://127.0.0.1:8003/mcp", order_mcp.name, order_mcp.instructions)
    order_mcp.run(transport="streamable-http")


if __name__ == "__main__":
    create_order_mcp_server()
