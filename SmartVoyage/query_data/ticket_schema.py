"""本地票务商品字段及对查询工具开放的列。"""
from dataclasses import dataclass
from types import MappingProxyType


@dataclass(frozen=True)
class TicketSchema:
    table: str
    item: str
    seat: str
    start: str
    location: tuple[str, ...]  # 用于等值过滤的地点字段。
    detail: tuple[str, ...]  # 只用于展示的字段。

    @property
    def filters(self):
        return (*self.location, self.start, self.item, self.seat)

    @property
    def columns(self):
        return ("id", *self.filters, *self.detail, "price", "remaining_seats")


ROUTE_COLUMNS = ("departure_city", "arrival_city", "departure_time")
TICKETS = MappingProxyType({
    "航班": TicketSchema("flight_tickets", "flight_number", "cabin_type",
                       ROUTE_COLUMNS[2], ROUTE_COLUMNS[:2], ("arrival_time",)),
    "火车": TicketSchema("train_tickets", "train_number", "seat_type",
                       ROUTE_COLUMNS[2], ROUTE_COLUMNS[:2], ("arrival_time",)),
    "演出": TicketSchema("concert_tickets", "artist", "ticket_type",
                       "start_time", ("city",), ("venue", "end_time")),
})
TICKETS_BY_TABLE = MappingProxyType({schema.table: schema for schema in TICKETS.values()})

# 提示词从同一白名单取表和字段，不对数据库开放额外权限。
TICKET_COLUMNS_TEXT = "\n".join(
    f"{schema.table}: {', '.join(schema.columns)}" for schema in TICKETS.values()
)


def check_ticket_schema(cur):
    # 在数据库就绪检查时读取真实列，业务请求不重复查元数据。
    cur.execute(
        "SELECT TABLE_NAME, COLUMN_NAME FROM information_schema.COLUMNS "
        "WHERE TABLE_SCHEMA=DATABASE() AND TABLE_NAME IN (%s, %s, %s)",
        tuple(TICKETS_BY_TABLE),
    )
    installed = {table: set() for table in TICKETS_BY_TABLE}
    for table, column in cur.fetchall():
        installed[table].add(column)
    for schema in TICKETS.values():
        missing = set(schema.columns) - installed[schema.table]
        if missing:
            raise ValueError(f"{schema.table} 缺少字段 {', '.join(sorted(missing))}")
