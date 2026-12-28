"""R09 只读就绪检查。启动时不调用付费模型，不执行订票工具。"""
import json
import os
import sys
import time
from urllib.parse import urlsplit

import mysql.connector
import requests

from SmartVoyage.config import Config
from SmartVoyage.query_data.ticket_schema import TICKETS_BY_TABLE, check_ticket_schema

conf = Config()
tools = {8004: {"search_guides"}, 8001: {"query_tickets", "query_realtime_tickets"},
         8002: {"query_weather", "list_weather_dates"},
         8003: {"order_flight", "order_train", "order_concert"}}
agents = {5005: "WeatherQueryAssistant", 5006: "TicketQueryAssistant", 5007: "TicketOrderAssistant"}


def database(shutdown=False):
    # 启动检查使用应用账号。只有已核实归属的本地 mysqld 才走显式关闭分支。
    with mysql.connector.connect(host=conf.host, port=conf.port, user="root" if shutdown else conf.user,
                                 password=os.getenv("MYSQL_ROOT_PASSWORD") if shutdown else conf.password,
                                 database=conf.database, connection_timeout=3, use_pure=True) as db:
        with db.cursor() as cur:
            if shutdown:
                cur.execute("SHUTDOWN")
                return
            check_ticket_schema(cur)
            for table in ("weather_data", *TICKETS_BY_TABLE):
                cur.execute(f"SELECT 1 FROM {table} LIMIT 1")
                cur.fetchall()


def probe(port):
    url = f"http://127.0.0.1:{port}"
    with requests.Session() as client:
        client.trust_env = False
        if port in tools:
            # R08 无状态 MCP，每次 HTTP 请求都独立返回 JSON。
            res = client.post(url + "/mcp", timeout=4, headers={"Accept": "application/json, text/event-stream"},
                              json={"jsonrpc": "2.0", "method": "tools/list", "params": {}, "id": 1})
            res.raise_for_status()
            names = {item["name"] for item in res.json()["result"]["tools"]}
            return tools[port] <= names
        if port == 8010:  # E01 验证 API 名称，避免把其他 HTTP 服务认作本项目。
            res = client.get(url + "/health", timeout=4)  # 只检查存活，不调用模型。
            return res.status_code == 200 and res.json() == {"status": "ok", "service": "SmartVoyage"}
        if port in agents:
            res = client.get(url + "/.well-known/agent.json", timeout=4)
            res.raise_for_status()
            return res.json()["name"] == agents[port]
        res = client.get(url + "/_stcore/health", timeout=4)
        return res.status_code == 200 and res.text.strip() == "ok"


def main():
    mode = sys.argv[1]
    if mode == "config":
        if not conf.api_key or not conf.model_name or not urlsplit(conf.base_url).hostname:
            sys.exit("Missing LLM configuration. Check SmartVoyage/.env")
        print(json.dumps(dict(host=conf.host, port=conf.port, gateway=urlsplit(conf.base_url).hostname)))
    elif mode == "storage":
        from SmartVoyage.services.storage import cache, transaction
        from redis.exceptions import RedisError
        with transaction() as cur:
            for table in ("sv_users", "sv_sessions", "sv_runs", "sv_messages"):
                cur.execute(f"SELECT 1 FROM {table} LIMIT 1")
                cur.fetchall()
        for attempt in range(15):
            try:
                cache.ping()
                break
            except RedisError:
                if attempt == 14:
                    raise
                time.sleep(1)
    elif mode == "shutdown":
        if conf.host not in ("localhost", "127.0.0.1") or conf.port != 3309:
            sys.exit("Refusing to shut down an external database")
        database(shutdown=True)
    elif mode == "database":
        deadline = time.monotonic() + int(sys.argv[2])
        while True:
            try:
                database()
                break
            except mysql.connector.Error as exc:
                if time.monotonic() >= deadline:
                    sys.exit(f"MySQL not ready, errno={exc.errno}")
                time.sleep(1)
    elif not probe(int(mode)):
        sys.exit("Unexpected service identity")


if __name__ == "__main__":
    try:
        main()
    except ValueError as exc:
        sys.exit(str(exc))
    except Exception as exc:
        sys.exit(f"Readiness check failed: {type(exc).__name__}")
