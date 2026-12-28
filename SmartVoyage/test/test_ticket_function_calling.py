"""R05 离线验证：预设模型回复，真实执行 LangChain 工具和消息循环。"""
import json
import unittest
from unittest.mock import Mock

from langchain_core.messages import AIMessage, ToolMessage
from langchain_core.tools import tool
from python_a2a import TaskState

from SmartVoyage.a2a_server.ticket_server import (
    MAX_CALLS, MAX_ROUNDS, run_ticket_agent, table_schema_string, ticket_prompt,
)


def request(identifier, seat=None):
    if seat:
        name = "query_realtime_tickets"
        args = dict(from_city="北京南", to_city="上海虹桥", train_date="2026-12-22", seat_type=seat)
    else:
        name = "query_tickets"
        args = {"sql": "SELECT * FROM flight_tickets WHERE flight_number = 'CA1521'"}
    return dict(name=name, args=args, id=identifier, type="tool_call")


def ask(*calls):
    return AIMessage(content="", tool_calls=list(calls))


class TicketLoopTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.executed = []
        self.model = Mock()
        self.invoke = self.model.bind_tools.return_value.invoke
        route = dict(departure_city="北京", arrival_city="上海",
                     departure_time="2026-12-22 08:00", arrival_time="2026-12-22 12:00")

        @tool
        async def query_tickets(sql: str):
            """模拟本地航班。"""
            self.executed.append(sql)
            row = dict(route, flight_number="CA1521", cabin_type="商务舱", price=2680, remaining_seats=0)
            return json.dumps(dict(status="success", source="本地MySQL样例", data=[row]))

        @tool
        async def query_realtime_tickets(from_city: str, to_city: str, train_date: str, seat_type: str):
            """模拟无票、异常和有票三种分支。"""
            self.executed.append(seat_type)
            if seat_type == "二等座":
                return json.dumps(dict(status="no_data", source="12306实时", message="二等座无票"))
            if seat_type == "异常":
                raise RuntimeError("模拟连接失败")
            if seat_type == "损坏":
                return "bad json"
            row = dict(route, train_number="G13", seat_type=seat_type, price=None, remaining_seats="有票")
            return json.dumps(dict(status="success", source="12306实时", data=[row]))

        self.tools = [query_tickets, query_realtime_tickets]

    async def run_case(self, *answers):
        self.invoke.side_effect = answers
        return await run_ticket_agent(self.model, self.tools, "查票")

    def test_prompt(self):
        messages = ticket_prompt.format_messages(today="2026-12-22", conversation="用户原始问题")
        self.assertEqual([m.type for m in messages], ["system", "human"])
        self.assertEqual(messages[1].content, "用户原始问题")
        self.assertNotIn("用户原始问题", messages[0].content)
        self.assertIn(table_schema_string, messages[0].content)
        for table in ("flight_tickets", "train_tickets", "concert_tickets"):
            self.assertEqual(table_schema_string.count(table + ":"), 1)
        self.assertNotIn("created_at", table_schema_string)
        for example in ["火车票 北京 上海", "机票 上海 广州", "演唱会 北京 刀郎", "示例四：火车票", "示例五：你好"]:
            self.assertIn(example, messages[0].content)

    async def test_compare(self):
        state, text = await self.run_case(
            ask(request("a"), request("b", "一等座")), AIMessage(content="来源不同，不能直接比较。"))
        self.assertEqual(state, TaskState.COMPLETED)
        self.model.bind_tools.assert_called_once_with(self.tools, tool_choice="auto")
        messages = self.invoke.call_args.args[0]
        self.assertEqual([m.type for m in messages], ["system", "human", "ai", "tool", "tool"])
        self.assertEqual([m.tool_call_id for m in messages if isinstance(m, ToolMessage)], ["a", "b"])
        for value in ["来源不同", "本地MySQL样例", "12306实时", "2680 元", "余票 0", "价格待询", "G13"]:
            self.assertIn(value, text)

    async def test_fallback(self):
        state, text = await self.run_case(
            ask(request("a", "二等座")), ask(request("b", "一等座")), AIMessage(content="有一等座。"))
        self.assertEqual(state, TaskState.COMPLETED)
        self.assertEqual(self.executed, ["二等座", "一等座"])
        self.assertEqual([len(c.args[0]) for c in self.invoke.call_args_list], [2, 4, 6])
        self.assertEqual(json.loads(self.invoke.call_args_list[1].args[0][-1].content)["status"], "no_data")
        self.assertIn("一等座", text)

    async def test_recovery(self):
        state, _ = await self.run_case(
            ask(request("a", "异常")), ask(request("b")), AIMessage(content="已查到机票。"))
        self.assertEqual(state, TaskState.COMPLETED)
        self.assertEqual(self.invoke.call_args_list[1].args[0][-1].status, "error")

    async def test_invalid_result(self):
        state, _ = await self.run_case(ask(request("a", "损坏")), AIMessage(content="假装成功"))
        self.assertEqual(state, TaskState.FAILED)

    async def test_unknown(self):
        call = request("a")
        call["name"] = "unknown"
        state, _ = await self.run_case(ask(call), AIMessage(content="查询结束"))
        self.assertEqual(state, TaskState.FAILED)
        self.assertFalse(self.executed)

    async def test_empty(self):
        state, text = await self.run_case(ask(request("a", "二等座")), AIMessage(content="没有票。"))
        self.assertEqual(state, TaskState.INPUT_REQUIRED)
        self.assertIn("二等座无票", text)

    async def test_clarification(self):
        result = await self.run_case(AIMessage(content="请提供日期。"))
        self.assertEqual(result, (TaskState.INPUT_REQUIRED, "请提供日期。"))
        self.assertFalse(self.executed)

    async def test_ids(self):
        for calls in [[request("")], [request("a"), request("a")]]:
            state, _ = await self.run_case(ask(*calls))
            self.assertEqual(state, TaskState.FAILED)
        self.assertFalse(self.executed)
        state, _ = await self.run_case(ask(request("a")), ask(request("a")))
        self.assertEqual(state, TaskState.FAILED)
        self.assertEqual(len(self.executed), 1)

    async def test_round_limit(self):
        state, _ = await self.run_case(*(ask(request(str(i))) for i in range(MAX_ROUNDS + 1)))
        self.assertEqual(state, TaskState.FAILED)
        self.assertEqual(len(self.executed), MAX_ROUNDS)

    async def test_call_limit(self):
        batch = [request(str(i)) for i in range(MAX_CALLS)]
        state, _ = await self.run_case(ask(*batch), ask(request("extra")))
        self.assertEqual(state, TaskState.FAILED)
        self.assertEqual(len(self.executed), MAX_CALLS)


if __name__ == "__main__":
    unittest.main()
