"""从外层目录运行 python -m SmartVoyage.test.weather_api_test。"""
import json
import os
import sys
import unittest
from datetime import datetime, timedelta
from pathlib import Path
from unittest.mock import patch

from SmartVoyage.utils import spider_weather as weather
from SmartVoyage.utils.format import DateEncoder


class WeatherTest(unittest.TestCase):
    def setUp(self):
        # 每次重新读取参考项目的北京 30 日样例，测试之间互不影响。
        path = Path(__file__).with_name("weather_data_exmple.txt")
        self.payload = json.loads(path.read_text(encoding="utf-8"))
        self.days = self.payload["daily"]

    def test_qweather_response(self):
        # 只替换 HTTP 响应，实际运行主源请求参数构造、业务码检查和逐日校验。
        env = {"QWEATHER_API_HOST": "sample.qweatherapi.com", "QWEATHER_API_KEY": "test"}
        with patch.dict(os.environ, env), patch.object(weather.requests, "get") as get:
            get.return_value.json.return_value = self.payload
            self.assertEqual(weather.collect("北京"), ("QWeather", self.days))
            self.assertEqual(get.call_args.kwargs["params"]["location"], "101010100")
            get.return_value.json.return_value = {"code": "403"}
            with self.assertRaises(ValueError):
                weather.fetch_weather_data("北京")

    def test_config(self):
        # 用临时环境覆盖配置，退出后原环境自动恢复。
        with patch.dict(os.environ, {"QWEATHER_API_HOST": "TEST.qweatherapi.com", "QWEATHER_API_KEY": "test"}):
            self.assertEqual(weather.Config().qweather_api_host, "test.qweatherapi.com")
            self.assertEqual(weather.Config().qweather_api_key, "test")
        with patch.object(weather.requests, "get") as get:
            with self.assertRaises(ValueError):
                weather.collect("未配置城市")
            with patch.dict(os.environ, {"QWEATHER_API_HOST": "invalid.example", "QWEATHER_API_KEY": "test"}):
                with self.assertRaises(ValueError):
                    weather.fetch_weather_data("北京")
            get.assert_not_called()

    def test_night(self):
        # 同一天白天晴、21 点下雨。零风速应保留，不能与缺测混淆。
        daily = {
            "time": ["2026-02-04"], "weather_code": [0],
            "temperature_2m_max": [12], "temperature_2m_min": [-2],
            "sunrise": ["2026-02-04T07:21"], "sunset": ["2026-02-04T17:37"],
            "precipitation_sum": [0], "wind_speed_10m_max": [10],
            "wind_direction_10m_dominant": [30],
            "relative_humidity_2m_max": [50], "surface_pressure_max": [1016],
        }
        hourly = {"time": ["2026-02-04T21:00"], "weather_code": [61],
                  "wind_direction_10m": [0], "wind_speed_10m": [0]}
        with patch.object(weather.requests, "get") as get:
            get.return_value.json.return_value = {"daily": daily, "hourly": hourly}
            day = weather.fetch_weather_data_open_meteo("北京")[0]
            self.assertEqual((day["textDay"], day["textNight"]), ("晴", "小雨"))
            self.assertEqual((day["windDirDay"], day["windDirNight"]), ("东北风", "北风"))
            self.assertEqual(day["windSpeedNight"], 0)
            hourly.clear()
            daily["weather_code"] = [999]
            day = weather.fetch_weather_data_open_meteo("北京")[0]
            self.assertIsNone(day.get("textNight"))
            self.assertEqual(day["textDay"], "天气码999")

    def test_sources(self):
        # 主源成功时不访问备用源；业务失败时切换，两者均失败时报告错误。
        with patch.object(weather, "fetch_weather_data", return_value=self.days) as primary, \
             patch.object(weather, "fetch_weather_data_open_meteo", return_value=self.days) as backup:
            self.assertEqual(weather.collect("北京")[0], "QWeather")
            backup.assert_not_called()
            # 重复日期、颠倒温度、非法时间均应切换备用源。
            first = self.days[0]
            for invalid in ([first, first], [dict(first, tempMin=100)], [dict(first, sunrise="26:00")]):
                primary.return_value = invalid
                self.assertEqual(weather.collect("北京")[0], "Open-Meteo")
            primary.return_value = []
            self.assertEqual(weather.collect("北京")[0], "Open-Meteo")
            backup.return_value = None
            with self.assertRaises(RuntimeError):
                weather.collect("北京")

    def test_freshness(self):
        # 固定时钟，精确测试 24 小时边界。
        now = datetime(2026, 2, 5, 10)
        with patch.object(weather, "now_local", return_value=now):
            self.assertTrue(weather.should_update_data(None))
            self.assertFalse(weather.should_update_data(now - timedelta(hours=23, minutes=59)))
            self.assertTrue(weather.should_update_data(now - timedelta(hours=24)))
            self.assertTrue(weather.should_update_data(now, force_update=True))

    def test_schedule(self):
        # 把下一次触发移到过去，实际走 run_pending，无需等到凌晨。
        with patch.object(weather, "update_weather") as update:
            scheduler = weather.setup_scheduler(["北京"])
            job = scheduler.jobs[0]
            self.assertEqual(job.at_time.hour, 1)
            self.assertEqual(job.at_time_zone.zone, "Asia/Shanghai")
            job.next_run = datetime.now() - timedelta(seconds=1)
            scheduler.run_pending()
            scheduler.run_pending()
            update.assert_called_once_with(True, ["北京"])

    def test_mysql(self):
        # MySQL 临时表只在本次连接内可见，断开后自动清理。
        test_sql = weather.UPSERT.replace("INSERT INTO weather_data ", "INSERT INTO test_weather ")
        self.assertIn("INSERT INTO test_weather ", test_sql)
        with weather.connect_db() as conn, conn.cursor() as cursor, patch.object(weather, "UPSERT", test_sql):
            cursor.execute("CREATE TEMPORARY TABLE test_weather LIKE weather_data")
            weather.store_weather_data(conn, "北京", self.days)
            cursor.execute("SELECT COUNT(*) FROM test_weather")
            self.assertEqual(cursor.fetchone()[0], 30)
            # 两个空时间必须变成 NULL，降水 0 仍写入数值。
            cursor.execute("SELECT moonrise, precip FROM test_weather WHERE fx_date='2026-02-08'")
            self.assertEqual(cursor.fetchone(), (None, 0))
            cursor.execute("SELECT moonset FROM test_weather WHERE fx_date='2026-02-23'")
            self.assertIsNone(cursor.fetchone()[0])
            # 同城同日再次写入，主键保留且温度改变。
            sql = "SELECT id, temp_max FROM test_weather WHERE city=%s AND fx_date=%s"
            params = ("北京", self.days[0]["fxDate"])
            cursor.execute(sql, params)
            old_id, old_max = cursor.fetchone()
            changed = dict(self.days[0], tempMax=old_max + 1)
            weather.store_weather_data(conn, "北京", [changed])
            cursor.execute(sql, params)
            self.assertEqual(cursor.fetchone(), (old_id, old_max + 1))
            # 第一行改回原值后第二行日期异常，检查整批回滚。
            with self.assertRaises(ValueError):
                weather.store_weather_data(conn, "北京", [self.days[0], {"fxDate": "bad-date"}])
            cursor.execute(sql, params)
            self.assertEqual(cursor.fetchone(), (old_id, old_max + 1))
            cursor.execute("SELECT COUNT(*) FROM test_weather")
            self.assertEqual(cursor.fetchone()[0], 30)


if __name__ == "__main__":
    # 显式指定 --live 才向和风发请求，不走备用源、不连接数据库。
    if sys.argv[1:] == ["--live"]:
        weather.truststore.inject_into_ssl()
        try:
            days = weather.fetch_weather_data("北京")
            if not isinstance(days, list) or not days:
                raise ValueError("空预报")
            print(f"和风北京预报 {len(days)} 天")
            print(json.dumps(days[0], cls=DateEncoder, ensure_ascii=False, indent=2))
        except (weather.requests.RequestException, ValueError) as exc:
            # 不回显密钥或完整请求内容。
            raise SystemExit(f"主源试验失败，请检查配置和网络（{type(exc).__name__}）") from None
    else:
        unittest.main(verbosity=2)
