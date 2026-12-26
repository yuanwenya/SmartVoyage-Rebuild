"""手动运行 python -m SmartVoyage.test.live_model，使用本地模型配置和隔离样例。"""
import sys
import logging
from getpass import getpass
from SmartVoyage.config import Config

conf = Config()
URL = conf.base_url
MODEL = conf.model_name


def verify(key):
    import httpx
    from openai import OpenAI
    # 禁止代理、重定向及 SDK 自动重试，客户端只连接指定网关。
    with httpx.Client(trust_env=False, follow_redirects=False, timeout=65) as http:
        client = OpenAI(api_key=key, base_url=URL, http_client=http, max_retries=0)
        response = client.chat.completions.create(
            model=MODEL, messages=[{"role": "user", "content": "你好，请简要介绍北京的旅游景点。"}])
        text = response.choices[0].message.content or ""
        print("OpenAI", response.model, "正文长度", len(text), text.replace(key, "[redacted]")[:140])
        if not text.strip():
            raise ValueError("empty")
        from langchain_openai import ChatOpenAI
        from types import SimpleNamespace
        from unittest.mock import patch
        from SmartVoyage import app
        import httpx
        model = ChatOpenAI(model=MODEL, api_key=key, base_url=URL, http_client=http,
                           http_async_client=httpx.AsyncClient(trust_env=False, follow_redirects=False),
                           temperature=0.1, max_retries=0, timeout=65)
        state = SimpleNamespace(llm=model, messages=[])
        with patch.object(app, "st", SimpleNamespace(session_state=state)):
            for question in ["查一下天气", "北京明天的天气和北京到上海的机票，如果晴天就帮我模拟预订一张CA1521商务舱"]:
                intents, queries, follow = app.intent_agent(question)
                print("R08", intents, queries, follow)
            check_tools(model)


def check_tools(model):
    from SmartVoyage.a2a_server.weather_server import run_weather_agent
    from SmartVoyage.a2a_server.order_server import run_order_agent
    from SmartVoyage.test.test_order_function_calling import flight
    from SmartVoyage.mcp_server.mcp_order_server import order_mcp
    from mcp.shared.memory import create_connected_server_and_client_session
    from langchain_mcp_adapters.tools import load_mcp_tools
    from langchain_core.tools import tool
    import asyncio
    import json

    @tool
    async def query_weather(sql: str):
        """查询天气 SELECT city, fx_date, text_day FROM weather_data WHERE city='北京' AND fx_date='2026-02-04'。"""
        print("Function Calling: query_weather，返回固定样例，未执行 SQL")
        return json.dumps({"status":"success","data":[{"city":"北京","fx_date":"2026-02-04","text_day":"晴"}]})

    async def run():
        state, text = await run_weather_agent(model, [query_weather], "查询北京2026-02-04白天天气")
        print("R04", state, text[:150])
        async with create_connected_server_and_client_session(order_mcp) as session:
            tools = await load_mcp_tools(session)
            for weather in ["晴", "雨"]:
                query = ("只有北京白天为晴才模拟预订2026-02-04 CA1521商务舱1张。否则不要预订。"
                         f"\n已知前置信息：\n- weather：北京2026-02-04白天为{weather}\n- flight：余票8张")
                state, text = await run_order_agent(model, tools, query, [flight.copy()])
                print("R06", weather, state, text[:160])
    asyncio.run(run())


if __name__ == "__main__":
    key = conf.api_key
    if not key and sys.stdin.isatty():
        key = getpass("LLM_API_KEY (hidden): ")
    if not key:
        sys.exit("LLM_API_KEY unavailable")
    logging.disable(logging.CRITICAL)
    try:
        verify(key.strip())
    except Exception as exc:
        print("验证中断", type(exc).__name__, "HTTP", getattr(exc, "status_code", None))
        sys.exit(1)
