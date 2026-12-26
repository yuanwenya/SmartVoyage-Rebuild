import json
import os

import mysql.connector

from SmartVoyage.config import Config
from SmartVoyage.create_logger import logger
from SmartVoyage.utils.errors import database_error
from SmartVoyage.utils.format import DateEncoder


class TicketService:
    def __init__(self):
        # 保存配置；查询时再建立连接，方便捕获连接失败。
        self.conf = Config()

    def execute_query(self, sql: str, params=()) -> str:
        try:
            # 每次调用独占一个连接，退出 with 块后自动关闭。
            with mysql.connector.connect(
                # 本机使用已验证可连接的纯 Python 驱动路径。
                use_pure=True,
                host=self.conf.host,
                port=self.conf.port,
                user="sv_query",
                password=os.getenv("SV_READER_PASSWORD", ""),
                database=self.conf.database,
                connection_timeout=5,
            ) as conn:
                # 本节只读演示数据。查询值与 SQL 模板分别传入。
                conn.start_transaction(readonly=True)
                with conn.cursor(dictionary=True) as cursor:
                    cursor.execute(sql, params)
                    rows = cursor.fetchall()

            # 空列表代表查询成功但没有匹配的票。
            if rows:
                result = {"status": "success", "data": rows}
            else:
                result = {"status": "no_data", "message": "未找到票务数据，请确认查询条件。"}
            return json.dumps(result, cls=DateEncoder, ensure_ascii=False)
        except mysql.connector.Error as exc:
            # 日志记录错误编号，调用方得到稳定的错误结构。
            logger.error("票务查询失败，MySQL 错误码 %s", exc.errno)
            return json.dumps(database_error(exc.errno), cls=DateEncoder, ensure_ascii=False)


if __name__ == "__main__":
    # 选用 insert2.sql 中已有的固定航班和起飞时间。
    service = TicketService()
    query = """
        SELECT flight_number, departure_city, arrival_city, departure_time,
               cabin_type, remaining_seats, price
        FROM flight_tickets
        WHERE flight_number = %s AND departure_time = %s
    """
    print(service.execute_query(query, ("CA1521", "2026-02-04 08:15:00")))
