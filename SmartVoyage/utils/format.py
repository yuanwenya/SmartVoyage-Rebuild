"""共享 JSON 编码器。日期、时间差和金额只在序列化时转换一次。"""
import json
from datetime import date, datetime, timedelta
from decimal import Decimal


class DateEncoder(json.JSONEncoder):
    def default(self, obj):
        # datetime 继承 date，先匹配子类以免丢失时分秒。
        if isinstance(obj, datetime):
            return obj.strftime("%Y-%m-%d %H:%M:%S")
        if isinstance(obj, date):
            return obj.isoformat()
        if isinstance(obj, timedelta):
            return str(obj)
        if isinstance(obj, Decimal):
            return float(obj)
        # 未知类型仍由标准库抛出 TypeError，避免默默丢失信息。
        return super().default(obj)
