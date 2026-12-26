"""固定模型输出，核对 R07 发送的真实 Task 对象。"""
import json
import unittest
from unittest.mock import AsyncMock, Mock, patch

from langchain_core.messages import AIMessage
from langchain_core.runnables import RunnableLambda
from python_a2a import Task, TaskState, TaskStatus
from SmartVoyage import main as cli
from SmartVoyage.utils.errors import database_error


def plan(queries, follow=""):
    return json.dumps(dict(intents=list(queries), user_queries=queries, follow_up_message=follow))


def reply(text, state=TaskState.COMPLETED):
    return Task(id="result", status=TaskStatus(state=state, message={"content": {"text": text}}),
                artifacts=[{"parts": [{"text": text}]}],
                metadata={"error": database_error(2003)} if state == TaskState.FAILED else {})


class MainTests(unittest.TestCase):
    def setUp(self):
        self.inputs, self.outputs = [], []

        def invoke(prompt):
            system, user = prompt.to_messages()
            self.assertEqual((system.type, user.type), ("system", "human"))
            self.inputs.append(user.content)
            return AIMessage(content=self.outputs.pop(0))

        self.network = Mock()
        self.send = AsyncMock()
        self.network.get_agent.return_value.send_task_async = self.send
        replacement = patch.multiple(cli, agent_network=self.network, llm=RunnableLambda(invoke), messages=[])
        replacement.start()
        self.addCleanup(replacement.stop)

    def test_dialog(self):
        self.outputs = [plan({"weather": "北京今天的天气"}),
                        plan({"weather": ""}, "请问查哪一天？"),
                        plan({"weather": "上海明天的天气"})]
        self.send.side_effect = [reply("北京晴"), reply("上海雨")]
        self.assertEqual(cli.process_user_input("北京今天天气？"), "北京晴")
        self.assertEqual(cli.process_user_input("查上海天气"), "请问查哪一天？")
        self.send.assert_awaited_once()
        self.assertEqual(cli.process_user_input("明天"), "上海雨")
        self.assertEqual(self.send.await_count, 2)
        text = self.send.await_args.args[0].message["content"]["text"]
        self.assertIn("请问查哪一天？", text)
        self.assertTrue(text.endswith("User: 上海明天的天气"))
        self.assertEqual(self.inputs[-1].count("明天"), 1)
        self.assertEqual(len(cli.messages), 6)
        self.assertEqual(len(self.inputs), 3)  # 每轮仅意图识别

    def test_local(self):
        self.outputs = [plan({"attraction": "杭州景点"}), "西湖",
                        plan({"out_of_scope": ""}, "你好"), "bad json"]
        self.assertEqual(cli.process_user_input("杭州景点"), "西湖")
        self.assertEqual(cli.process_user_input("你好"), "你好")
        self.assertIn("JSON", cli.process_user_input("异常"))
        self.send.assert_not_awaited()

    def test_order_last(self):
        self.outputs = [plan({"order": "晴天才订", "flight": "查票", "weather": "查天气"})]
        self.send.side_effect = [reply("有票"), reply("晴"), reply("模拟回执")]
        self.assertEqual(cli.route("条件订票"), "有票\n\n晴\n\n模拟回执")
        self.assertEqual([c.args[0] for c in self.network.get_agent.call_args_list],
                         ["TicketQueryAssistant", "WeatherQueryAssistant", "TicketOrderAssistant"])
        self.assertIn("- flight：有票\n- weather：晴", self.send.await_args.args[0].message["content"]["text"])

    def test_block_order(self):
        for state in [TaskState.FAILED, TaskState.INPUT_REQUIRED]:
            self.outputs = [plan({"weather": "查天气", "order": "晴天才订"})]
            self.send.return_value = reply("服务不可用" if state == TaskState.FAILED else "哪天？", state)
            result = cli.route("条件订票")
            self.assertIn("跳过模拟订票", result)
            self.assertIn("DATABASE_UNAVAILABLE" if state == TaskState.FAILED else "哪天？", result)
        self.assertEqual(self.send.await_count, 2)

    def test_cli(self):
        with patch.object(cli, "AgentNetwork", return_value=self.network), patch.object(cli, "TaskClient"), patch.object(cli, "ChatOpenAI"), \
                patch("builtins.input", side_effect=["", "cards", "quit"]), patch("builtins.print"):
            cli.main()
        self.assertEqual(self.network.add.call_count, 3)
        self.assertEqual(self.network.get_agent_card.call_count, 6)
        self.send.assert_not_awaited()
