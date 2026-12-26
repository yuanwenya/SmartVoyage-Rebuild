"""离线测试使用真实 AgentExecutor、MCP 会话和三个模拟函数，不需要密钥。"""
import unittest
from unittest.mock import AsyncMock, patch

from langchain_core.messages import AIMessage, ToolMessage
from langchain_core.runnables import RunnableLambda
from langchain_mcp_adapters.tools import load_mcp_tools
from mcp.shared.memory import create_connected_server_and_client_session
from python_a2a import Task, TaskState, TaskStatus

from SmartVoyage.a2a_server import order_server as order
from SmartVoyage.mcp_server.mcp_order_server import order_mcp


class ScriptedModel:
    def __init__(self, *answers):
        self.answers = iter(answers)
        self.history = []

    def bind_tools(self, tools):
        def reply(prompt):
            self.history.append(prompt.to_messages())
            return next(self.answers)
        return RunnableLambda(reply)


def ask(name, args):
    return AIMessage(content="", tool_calls=[
        {"name": name, "args": args, "id": "order_1", "type": "tool_call"}
    ])


flight = dict(departure_time="2026-02-04 08:15:00", flight_number="CA1521",
              cabin_type="商务舱", remaining_seats=8, source="本地MySQL样例")
train = dict(departure_time="2026-12-22 16:00", train_number="G13",
             seat_type="二等座", remaining_seats="有票", source="12306实时")
concert = dict(start_time="2026-02-04 19:00:00", artist="覃宜杨",
               venue="西安奥体中心体育场", ticket_type="普通票", remaining_seats=8500)


class OrderTests(unittest.IsolatedAsyncioTestCase):
    async def run_agent(self, model, row):
        async with create_connected_server_and_client_session(order_mcp) as session:
            tools = await load_mcp_tools(session)
            return await order.run_order_agent(model, tools, "模拟预订1张", [row])

    async def test_three_tools(self):
        for row, expected in [(flight, "order_flight"), (train, "order_train"), (concert, "order_concert")]:
            name, args = order.order_args(row)
            self.assertEqual(name, expected)
            model = ScriptedModel(ask(name, dict(args, number=1)), AIMessage(content="结束"))
            state, text = await self.run_agent(model, row)
            self.assertEqual(state, TaskState.COMPLETED)
            self.assertIn("【模拟】", text)
            self.assertIsInstance(model.history[1][-1], ToolMessage)
            self.assertEqual(model.history[1][-1].tool_call_id, "order_1")

    async def test_no_call(self):
        state, _ = await self.run_agent(ScriptedModel(AIMessage(content="请提供张数")), flight)
        self.assertEqual(state, TaskState.INPUT_REQUIRED)

    async def test_invalid_plan(self):
        name, args = order.order_args(flight)
        for change in [dict(number=0), dict(number=9), dict(number=1, seat_type="经济舱")]:
            state, _ = await self.run_agent(ScriptedModel(ask(name, {**args, **change})), flight)
            self.assertEqual(state, TaskState.INPUT_REQUIRED)

    async def test_unknown_count(self):
        name, args = order.order_args(train)
        state, _ = await self.run_agent(ScriptedModel(ask(name, dict(args, number=2))), train)
        self.assertEqual(state, TaskState.INPUT_REQUIRED)

    async def test_duplicate(self):
        name, args = order.order_args(flight)
        call = ask(name, dict(args, number=1))
        with patch("SmartVoyage.mcp_server.mcp_order_server.simulate", return_value="【模拟】测试") as fn:
            state, _ = await self.run_agent(ScriptedModel(call, call), flight)
            self.assertEqual(state, TaskState.COMPLETED)
            fn.assert_called_once()

    async def test_unfinished_query(self):
        for state in (TaskState.INPUT_REQUIRED, TaskState.FAILED):
            client = AsyncMock()
            client.send_task_async.return_value = Task(id="child", status=TaskStatus(
                state=state, message={"role": "agent", "content": {"text": "未查到余票"}}))
            server = order.TicketOrderServer(model=ScriptedModel(), ticket_client=client)
            with patch.object(order, "order_tickets") as submit:
                if state == TaskState.INPUT_REQUIRED:
                    with self.assertRaises(order.NeedInput):
                        await server.process("模拟订票")
                else:
                    self.assertEqual((await server.process("模拟订票"))[0], TaskState.FAILED)
                submit.assert_not_awaited()


if __name__ == "__main__":
    unittest.main()
