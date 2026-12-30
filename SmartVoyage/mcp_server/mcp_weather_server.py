#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
文件名: mcp_weather_server.py
作者: ZZS
项目: LlmProject
创建日期: 2026/2/4
描述: 
"""
import mysql.connector
import json
import os
from SmartVoyage.deployment.trace import tool_received
import re
from datetime import date

from mcp.server.fastmcp import FastMCP

from SmartVoyage.config import Config
from SmartVoyage.create_logger import logger
from SmartVoyage.utils.errors import database_error, failure
from SmartVoyage.utils.format import DateEncoder

conf = Config()

# 天气服务类
class WeatherService:  # 定义天气服务类，封装数据库操作逻辑
    # 保留上游 SQL 形参，只接受天气表的单日、日期范围和限量查询。
    # 用户和模型给出的字符串只用来提取条件，不直接发给数据库。
    fields = "city, fx_date, temp_max, temp_min, text_day, text_night, humidity, wind_dir_day, precip"
    pattern = re.compile(
        r"""SELECT (?P<cols>\*|[a-z_, ]+) FROM weather_data WHERE city *= *['"](?P<city>[\u4e00-\u9fff]{1,50})['"]"""
        r"""(?: AND fx_date *(?:(?P<op>=|BETWEEN) *)['"](?P<start>\d{4}-\d{2}-\d{2})['"]"""
        r"""(?: AND ['"](?P<end>\d{4}-\d{2}-\d{2})['"])?)?"""
        r"""(?: ORDER BY fx_date(?: ASC)?)?(?: LIMIT (?P<limit>\d{1,2}))?;?""",
        re.I,
    )

    def __init__(self):
        # 每次调用新建连接，避免多个工具请求共享一个游标或过期连接。
        self.conf = conf

    def build_query(self, sql):
        # 将换行和多余空格合并，fullmatch 要求整句符合格式。
        match = self.pattern.fullmatch(" ".join(sql.split()))
        if not match:
            raise ValueError("只支持指定城市的天气查询")
        cols, city, op, start, end, limit = match.groups()
        if op and (op.upper() == "BETWEEN") != bool(end):
            raise ValueError("请核对起止日期")
        if cols != "*" and cols.lower().replace(" ", "") != self.fields.replace(" ", ""):
            raise ValueError("请使用提示词中的天气字段")
        if limit and int(limit) == 0:
            raise ValueError("条数不能为零")
        if not start and not limit:
            raise ValueError("请指定日期或条数")
        query = "SELECT " + ("*" if cols == "*" else self.fields) + " FROM weather_data WHERE city=%s"
        params = [city]
        if start:
            first = date.fromisoformat(start)
            last = date.fromisoformat(end) if end else first
            if not 0 <= (last - first).days < 30:
                raise ValueError("日期范围须为 1 至 30 天")
            query += " AND fx_date BETWEEN %s AND %s"
            params.extend([first, last])
        query += " ORDER BY fx_date LIMIT %s"
        params.append(min(int(limit or 30), 30))
        return query, tuple(params)

    def execute_query(self, sql: str) -> str:
        try:
            query, params = self.build_query(sql)
        except ValueError as exc:
            return json.dumps(failure("INVALID_QUERY_PARAMETER", str(exc), "weather_mcp", correctable=True), cls=DateEncoder, ensure_ascii=False)
        return self._read(query, params)

    def available_dates(self, city: str) -> str:
        # 只返回表里实际有记录的日期，不能从最大最小日期推断中间没有缺天。
        if not re.fullmatch(r"[\u4e00-\u9fff]{1,50}", city.strip()):
            return json.dumps(failure("INVALID_QUERY_PARAMETER", "城市必须为 1 到 50 个汉字", "weather_mcp", correctable=True), cls=DateEncoder, ensure_ascii=False)
        return self._read(
            "SELECT city, fx_date FROM weather_data WHERE city=%s ORDER BY fx_date DESC LIMIT 30",
            (city.strip(),),
        )

    def _read(self, query, params):
        # 只有上面两个入口可以构造查询模板。每次读取使用独立的只读事务。
        try:
            with mysql.connector.connect(
                host=self.conf.host, port=self.conf.port, user="sv_query",
                password=os.getenv("SV_READER_PASSWORD", ""), database=self.conf.database,
                charset="utf8mb4", use_pure=True, connection_timeout=5,
            ) as conn:
                conn.start_transaction(readonly=True)
                with conn.cursor(dictionary=True) as cursor:
                    cursor.execute(query, params)
                    results = cursor.fetchall()
            # DateEncoder 自动处理嵌套列表里的日期、时间及 Decimal。
            return json.dumps(
                {"status": "success", "data": results}
                if results
                else {"status": "no_data", "message": "未找到天气数据，可能数据源尚未更新，请稍后再试。"},
                cls=DateEncoder,
                ensure_ascii=False,
            )
        except mysql.connector.Error as exc:
            logger.error("天气查询失败，MySQL 错误码 %s", exc.errno)
            return json.dumps(database_error(exc.errno), cls=DateEncoder, ensure_ascii=False)
        except Exception as e:
            logger.error("天气查询错误 %s", type(e).__name__)
            # 返回错误JSON响应
            return json.dumps(failure("WEATHER_QUERY_FAILED", "天气查询失败", "weather_mcp"), cls=DateEncoder, ensure_ascii=False)


# 创建天气MCP服务器
def create_weather_mcp_server():
    # 创建FastMCP实例
    weather_mcp = FastMCP(name="WeatherTools",
                         instructions="天气查询工具，基于 weather_data 表。",
                         log_level="ERROR",
                         stateless_http=True, json_response=True, host=os.getenv("SV_BIND_HOST", "127.0.0.1"), port=8002)

    # 实例化天气服务对象
    service = WeatherService()

    @weather_mcp.tool(
        name="query_weather",
        description=(
            "查指定城市某日或连续最多30天的天气。sql 必须使用以下格式，替换城市和日期："
            f"SELECT {service.fields} FROM weather_data WHERE city = '西安' AND fx_date = '2026-12-22'。"
            "范围查询把最后的等号和日期改为 BETWEEN '2026-12-22' AND '2026-12-24' ORDER BY fx_date。"
            "只传纯 SQL，示例日期不代表今天。"
        ),
    )
    def query_weather(sql: str) -> str:
        tool_received(weather_mcp)
        logger.info("收到 query_weather 请求")
        return service.execute_query(sql)

    @weather_mcp.tool(
        name="list_weather_dates",
        description="查询某城市最近的最多30个有记录的日期，可包含历史日期。只需城市，不返回天气详情。",
    )
    def list_weather_dates(city: str) -> str:
        tool_received(weather_mcp)
        logger.info("收到 list_weather_dates 请求")
        return service.available_dates(city)

    # 打印服务器信息
    logger.info("=== 天气MCP服务器信息 ===")
    logger.info(f"名称: {weather_mcp.name}")
    logger.info(f"描述: {weather_mcp.instructions}")

    # 运行服务器
    try:
        print("服务器已启动，请访问 http://127.0.0.1:8002/mcp")
        weather_mcp.run(transport="streamable-http")  # 使用 streamable-http 传输方式
    except Exception as e:
        print(f"服务器启动失败: {e}")


if __name__ == '__main__':
    create_weather_mcp_server()



# if __name__ == "__main__":
#     service = WeatherService()
#     sql = "SELECT * FROM weather_data WHERE city='西安' limit 2"
#     print(service.execute_query(sql))

    # {"status": "success", "data": results}

    # {"status": "success",
    # "data":
    #   [
    #   {"id": 1, "city": "西安", "fx_date": "2026-02-04", "sunrise": "7:21:00",
    #       "sunset": "17:37:00", "moonrise": "20:21:00", "moonset": "8:41:00",
    #       "moon_phase": "亏凸月", "moon_phase_icon": "805", "temp_max": 12,
    #       "temp_min": -2, "icon_day": "100", "text_day": "晴", "icon_night": "150",
    #       "text_night": "晴", "wind360_day": 225, "wind_dir_day": "西南风", "wind_scale_day": "1-3",
    #       "wind_speed_day": 3, "wind360_night": 0, "wind_dir_night": "北风", "wind_scale_night": "1-3",
    #       "wind_speed_night": 16, "precip": 0.0, "uv_index": 3, "humidity": 29, "pressure": 1016,
    #       "vis": 25, "cloud": 0, "update_time": "2026-02-04 11:13:00"},
    #   {"id": 2, "city": "西安", "fx_date": "2026-02-05", "sunrise": "7:20:00", "sunset": "17:38:00",
    #       "moonrise": "21:26:00", "moonset": "9:03:00", "moon_phase": "亏凸月", "moon_phase_icon": "805",
    #       "temp_max": 3, "temp_min": -7, "icon_day": "101", "text_day": "多云", "icon_night": "151",
    #       "text_night": "多云", "wind360_day": 0, "wind_dir_day": "北风", "wind_scale_day": "1-3",
    #       "wind_speed_day": 16, "wind360_night": 45, "wind_dir_night": "东北风", "wind_scale_night": "1-3",
    #       "wind_speed_night": 3, "precip": 0.0, "uv_index": 2, "humidity": 19, "pressure": 1030, "vis": 25,
    #       "cloud": 0, "update_time": "2026-02-04 11:13:00"}
    #   ]
    #  }
