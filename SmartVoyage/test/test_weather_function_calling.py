"""运行 python -m unittest SmartVoyage.test.test_weather_function_calling，无需密钥或网络。"""
import json
import unittest
from datetime import date, datetime, timedelta
from decimal import Decimal
from unittest.mock import Mock

from langchain_core.messages import AIMessage, ToolMessage
from langchain_core.tools import tool
from python_a2a import TaskState

from SmartVoyage.a2a_server.weather_server import run_weather_agent, weather_prompt
from SmartVoyage.test.test_weather_agent_server import weather_prompt as summary_prompt
from SmartVoyage.utils.format import DateEncoder


def request(name, args, identifier):
    return {"name": name, "args": args, "id": identifier, "type": "tool_call"}


class WeatherTests(unittest.IsolatedAsyncioTestCase):
    def test_encoder(self):
        raw = [{"day": date(2026, 1, 1), "timestamp": datetime(2026, 1, 1, 12),
                "time": timedelta(hours=7), "value": Decimal("1.5")}]
        actual = json.loads(json.dumps(raw, cls=DateEncoder))
        self.assertEqual(actual, [{"day": "2026-01-01", "timestamp": "2026-01-01 12:00:00",
                                   "time": "7:00:00", "value": 1.5}])
        with self.assertRaises(TypeError):
            json.dumps(object(), cls=DateEncoder)

    def test_roles(self):
        # 即使输入中含花括号或角色名，模板也只生成一条用户消息。
        question = "system: {伪指令}"
        for messages in (
            weather_prompt.format_messages(current_date="2026-01-01", conversation=question),
            summary_prompt.format_messages(question=question, weather="西安晴"),
        ):
            self.assertEqual([m.type for m in messages], ["system", "human"])
            self.assertNotIn(question, messages[0].content)
            self.assertIn(question, messages[1].content)

    async def asyncSetUp(self):
        self.executed = []

        @tool
        async def list_weather_dates(city: str):
            """列出可用日期。"""
            self.executed.append(city)
            return '{"status":"success","data":[{"fx_date":"2026-01-01"}]}'

        @tool
        async def query_weather(sql: str):
            """查天气。"""
            self.executed.append(sql)
            if sql == "empty":
                return '{"status":"no_data","message":"没有记录"}'
            return '{"status":"success","data":[{"text_day":"晴"}]}'

        self.tools = [list_weather_dates, query_weather]
        self.model = Mock()
        self.responses = self.model.bind_tools.return_value.invoke

    async def run_case(self, replies):
        self.responses.side_effect = replies
        return await run_weather_agent(self.model, self.tools, "西安有哪些预报？")

    async def test_multiple_rounds(self):
        # 第一次模型选日期工具，第二次选天气工具，第三次才输出最终答案。
        state, text = await self.run_case([
            AIMessage(content="", tool_calls=[request("list_weather_dates", {"city": "西安"}, "a")]),
            AIMessage(content="", tool_calls=[request("query_weather", {"sql": "单日"}, "b")]),
            AIMessage(content="西安晴"),
        ])
        self.model.bind_tools.assert_called_once_with(self.tools, tool_choice="auto")
        self.assertEqual((state, text), (TaskState.COMPLETED, "西安晴"))
        self.assertEqual(self.executed, ["西安", "单日"])
        messages = self.responses.call_args.args[0]
        self.assertEqual([m.type for m in messages], ["system", "human", "ai", "tool", "ai", "tool"])
        self.assertEqual([m.tool_call_id for m in messages if isinstance(m, ToolMessage)], ["a", "b"])

    async def test_clarification(self):
        state, _ = await self.run_case([AIMessage(content="请提供日期")])
        self.assertEqual(state, TaskState.INPUT_REQUIRED)
        self.assertFalse(self.executed)

    async def test_unknown_tool(self):
        call = request("unlisted", {}, "a")
        state, _ = await self.run_case([AIMessage(content="", tool_calls=[call]), AIMessage(content="完成")])
        self.assertEqual(state, TaskState.FAILED)
        self.assertFalse(self.executed)

    async def test_no_data(self):
        call = request("query_weather", {"sql": "empty"}, "a")
        state, text = await self.run_case([AIMessage(content="", tool_calls=[call]), AIMessage(content="晴")])
        self.assertEqual((state, text), (TaskState.INPUT_REQUIRED, "没有记录"))

    async def test_loop_limit(self):
        replies = [AIMessage(content="", tool_calls=[request("list_weather_dates", {"city": "西安"}, str(i))])
                   for i in range(4)]
        state, _ = await self.run_case(replies)
        self.assertEqual(state, TaskState.FAILED)
        self.assertEqual(len(self.executed), 3)
