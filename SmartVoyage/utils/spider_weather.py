"""R03：一次运行更新五座城市；加 --schedule 保持每日采集。"""
import argparse
import re
import time
from datetime import date, datetime, timedelta

import mysql.connector
import pytz
import requests
import schedule
import truststore

from SmartVoyage.config import Config, PROJECT_ROOT
from SmartVoyage.create_logger import logger

# 和风使用城市编号，Open-Meteo 使用纬度、经度。
CITIES = {
    "北京": ("101010100", 39.9042, 116.4074),
    "上海": ("101020100", 31.2304, 121.4737),
    "广州": ("101280101", 23.1291, 113.2644),
    "深圳": ("101280601", 22.5431, 114.0579),
    "西安": ("101110101", 34.3416, 108.9398),
}
TZ = pytz.timezone("Asia/Shanghai")


def now_local():
    # MySQL DATETIME 不保存时区，统一用上海当地时间读写。
    return datetime.now(TZ).replace(tzinfo=None, microsecond=0)


def connect_db():
    # 沿用 R01 的账号和 R02 已验证的连接方式。
    conf = Config()
    return mysql.connector.connect(
        host=conf.host, port=conf.port, user=conf.user, password=conf.password,
        database=conf.database, charset="utf8mb4", use_pure=True, connection_timeout=5,
    )


def ensure_weather_table():
    # 沿用 R02 的定义，只执行天气表这一条 DDL，禁止执行整份初始化脚本。
    schema = (PROJECT_ROOT / "sql" / "sql_data.sql").read_text(encoding="utf-8")
    start = "CREATE TABLE IF NOT EXISTS weather_data ("
    if schema.count(start) != 1:
        raise RuntimeError("请核对 R02 天气表定义")
    ddl = start + schema.split(start, 1)[1].split(";", 1)[0]
    with connect_db() as conn, conn.cursor() as cursor:
        cursor.execute(ddl)
        conn.commit()


def get_latest_update_time(cursor, city):
    # 只检查这个城市的最近写入时间，空表时聚合结果为 NULL。
    cursor.execute("SELECT MAX(update_time) FROM weather_data WHERE city=%s", (city,))
    return cursor.fetchone()[0]


def should_update_data(latest_time, force_update=False):
    # 没有记录或明确要求刷新时直接采集。
    if force_update or latest_time is None:
        return True
    return now_local() - latest_time >= timedelta(hours=24)


def fetch_weather_data(city):
    # 仅向用户配置的和风 API 主机发送本人密钥。
    conf = Config()
    key = conf.qweather_api_key
    host = conf.qweather_api_host
    if not key or not re.fullmatch(r"[A-Za-z0-9.-]+\.qweatherapi\.com", host):
        raise ValueError("未配置有效的和风主机和密钥")
    response = requests.get(
        f"https://{host}/v7/weather/30d", params={"location": CITIES[city][0]},
        headers={"X-QW-Api-Key": key}, timeout=10, allow_redirects=False,
    )
    response.raise_for_status()
    # requests 已处理 HTTP 压缩，直接解析响应。
    data = response.json()
    if not isinstance(data, dict) or data.get("code") != "200":
        raise ValueError("和风业务状态异常")
    return data.get("daily")


# 供应商天气代码转换为中文描述，未知编码保留数字。
WMO = {
    0: "晴", 1: "晴间多云", 2: "多云", 3: "阴", 45: "雾", 48: "雾凇",
    51: "毛毛雨", 53: "小雨", 55: "中雨", 56: "冻毛毛雨", 57: "冻毛毛雨",
    61: "小雨", 63: "中雨", 65: "大雨", 66: "冻雨", 67: "冻雨",
    71: "小雪", 73: "中雪", 75: "大雪", 77: "米雪", 80: "阵雨",
    81: "阵雨", 82: "强阵雨", 85: "阵雪", 86: "阵雪", 95: "雷阵雨",
    96: "雷阵雨伴冰雹", 99: "强雷阵雨伴冰雹",
}


def wind_direction_text(degree):
    # 八个方向相隔 45 度，向最近的方向取整。
    directions = ("北风", "东北风", "东风", "东南风", "南风", "西南风", "西风", "西北风")
    return directions[int((degree + 22.5) // 45) % 8]


def wind_scale_text(speed):
    # 参考项目根据 km/h 给出近似等级区间。
    for limit, label in [(1, "0"), (6, "1-2"), (12, "2-3"), (20, "3-4"),
                         (29, "4-5"), (39, "5-6"), (50, "6-7"), (62, "7-8")]:
        if speed < limit:
            return label
    return "8-9"


def fetch_weather_data_open_meteo(city):
    _, lat, lon = CITIES[city]
    params = {
        "latitude": lat, "longitude": lon, "timezone": "Asia/Shanghai", "forecast_days": 7,
        # 按上海当地时间取当晚 21 点预报，避免把白天数据复制到夜间。
        "hourly": "weather_code,wind_speed_10m,wind_direction_10m",
        "daily": "weather_code,temperature_2m_max,temperature_2m_min,sunrise,sunset,"
                 "precipitation_sum,wind_speed_10m_max,wind_direction_10m_dominant,"
                 "relative_humidity_2m_max,surface_pressure_max",
    }
    response = requests.get("https://api.open-meteo.com/v1/forecast", params=params, timeout=15)
    response.raise_for_status()
    payload = response.json()
    daily = payload["daily"]
    hourly = payload.get("hourly") or {}
    # 用完整时间字符串匹配日期，不能假设每一天都恰好有 24 条数据。
    by_time = {t: i for i, t in enumerate(hourly.get("time") or [])}
    days = []
    # 同一索引代表同一天。从按列返回的数组拼回逐日字典。
    for i, day in enumerate(daily["time"]):
        code = int(daily["weather_code"][i])
        speed = daily["wind_speed_10m_max"][i]
        degree = daily["wind_direction_10m_dominant"][i]
        # 夜间缺测时保留空值。0 度风向和 0 风速都是有效值。
        night = {}
        j = by_time.get(day + "T21:00")
        if j is not None:
            def hourly_value(name):
                series = hourly.get(name) or []
                return series[j] if j < len(series) else None

            night_code = hourly_value("weather_code")
            night_speed = hourly_value("wind_speed_10m")
            night_degree = hourly_value("wind_direction_10m")
            if night_code is not None:
                night["iconNight"] = str(night_code)
                night["textNight"] = WMO.get(night_code, f"天气码{night_code}")
            if night_speed is not None:
                night["windSpeedNight"] = round(night_speed)
                night["windScaleNight"] = wind_scale_text(night_speed)
            if night_degree is not None:
                night["wind360Night"] = round(night_degree)
                night["windDirNight"] = wind_direction_text(night_degree)
        days.append({
            "fxDate": day,
            "tempMax": round(daily["temperature_2m_max"][i]),
            "tempMin": round(daily["temperature_2m_min"][i]),
            "sunrise": daily["sunrise"][i][11:16], "sunset": daily["sunset"][i][11:16],
            "iconDay": str(code), "textDay": WMO.get(code, f"天气码{code}"),
            "precip": daily["precipitation_sum"][i],
            "wind360Day": round(degree), "windDirDay": wind_direction_text(degree),
            "windScaleDay": wind_scale_text(speed), "windSpeedDay": round(speed),
            "humidity": daily["relative_humidity_2m_max"][i],
            "pressure": round(daily["surface_pressure_max"][i]),
            **night,  # 缺失的夜间字段和月相在写入时转成 NULL。
        })
    return days


def collect(city):
    # 未知城市在发送任何请求前拒绝，防止错写北京数据。
    if city not in CITIES:
        raise ValueError("未配置城市编号与坐标")
    # HTTP 成功后仍需检查业务数据，避免空预报误刷新缓存。
    for source, fetch in [("QWeather", fetch_weather_data), ("Open-Meteo", fetch_weather_data_open_meteo)]:
        try:
            days = fetch(city)
            if not isinstance(days, list) or not days:
                raise ValueError("空预报")
            seen = set()
            for day in days:
                # 缺日期、重复日期及无效温度不能进入数据库。
                if not isinstance(day, dict):
                    raise ValueError("无效的单日预报")
                forecast_date = date.fromisoformat(day["fxDate"])
                if forecast_date in seen or int(day["tempMax"]) < int(day["tempMin"]):
                    raise ValueError("日期重复或高低温颠倒")
                seen.add(forecast_date)
                if not isinstance(day.get("textDay"), str) or not day["textDay"].strip():
                    raise ValueError("缺天气描述")
                for key in ("sunrise", "sunset", "moonrise", "moonset"):
                    if day.get(key):
                        datetime.strptime(day[key], "%H:%M")
            return source, days
        except (requests.RequestException, ValueError, KeyError, TypeError, IndexError, OverflowError, AttributeError) as exc:
            logger.warning("%s %s 不可用，原因类型 %s", city, source, type(exc).__name__)
    raise RuntimeError("两个天气源均不可用")


# 与 weather_data 的字段顺序一一对应，SQL 标识符只取自固定列表。
FIELDS = (
    "sunrise sunset moonrise moonset moonPhase moonPhaseIcon tempMax tempMin "
    "iconDay textDay iconNight textNight wind360Day windDirDay windScaleDay windSpeedDay "
    "wind360Night windDirNight windScaleNight windSpeedNight precip uvIndex humidity pressure vis cloud"
).split()
COLUMNS = [re.sub(r"[A-Z]", lambda m: "_" + m.group().lower(), key) for key in FIELDS]
ALL_COLUMNS = ["city", "fx_date", *COLUMNS, "update_time"]
# 同城同日命中唯一键时只替换预报字段和更新时间。
UPSERT = (
    f"INSERT INTO weather_data ({', '.join(ALL_COLUMNS)}) "
    f"VALUES ({', '.join(['%s'] * len(ALL_COLUMNS))}) AS incoming "
    "ON DUPLICATE KEY UPDATE "
    + ", ".join(f"{col}=incoming.{col}" for col in [*COLUMNS, "update_time"])
)


def store_weather_data(conn, city, days):
    # 一座城市的一批预报共用同一时间，任意一天写入失败就整批回滚。
    stamp = now_local()
    try:
        with conn.cursor() as cursor:
            for day in days:
                # 空的月升时间等写 NULL，数值 0 仍然保留。
                values = [None if day.get(key) == "" else day.get(key) for key in FIELDS]
                cursor.execute(UPSERT, (city, date.fromisoformat(day["fxDate"]), *values, stamp))
        conn.commit()
    except Exception:
        conn.rollback()
        raise


def update_weather(force_update=False, cities=CITIES):
    results = {}
    for city in cities:
        try:
            # 查询完先释放连接，等待 HTTP 时不占用事务。
            with connect_db() as conn, conn.cursor() as cursor:
                latest = get_latest_update_time(cursor, city)
            if not should_update_data(latest, force_update):
                results[city] = "跳过"
            else:
                source, days = collect(city)
                with connect_db() as conn:
                    store_weather_data(conn, city, days)
                results[city] = f"{source} {len(days)} 天"
            logger.info("%s %s", city, results[city])
        except (mysql.connector.Error, RuntimeError, ValueError) as exc:
            # 单城失败保留已有数据，其他城市继续。
            results[city] = "失败"
            logger.error("%s 更新失败 %s", city, exc)
    return results


def setup_scheduler(cities):
    scheduler = schedule.Scheduler()
    # 每天上海时间 01:00 主动刷新，避免首次运行较晚导致次日被 24 小时规则跳过。
    scheduler.every().day.at("01:00", "Asia/Shanghai").do(update_weather, True, cities)
    return scheduler


if __name__ == "__main__":
    # 仅在采集进程启用系统证书信任库。
    truststore.inject_into_ssl()
    parser = argparse.ArgumentParser()
    parser.add_argument("--city", choices=CITIES, action="append")
    parser.add_argument("--force", action="store_true")
    parser.add_argument("--schedule", action="store_true")
    args = parser.parse_args()
    selected = args.city or list(CITIES)
    # 与上游入口一致，库已存在但天气表缺失时先建表。
    ensure_weather_table()
    status = update_weather(args.force, selected)
    if args.schedule:
        scheduler = setup_scheduler(selected)
        while True:
            scheduler.run_pending()
            time.sleep(30)
    raise SystemExit(1 if "失败" in status.values() else 0)
