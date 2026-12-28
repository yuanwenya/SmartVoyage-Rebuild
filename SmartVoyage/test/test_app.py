"""R08 离线验收。网络边界用异步测试替身，页面用真实 Streamlit AppTest。"""
import asyncio
import requests
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

from langchain_core.messages import AIMessage
from langchain_core.runnables import RunnableLambda
from python_a2a import TaskState
from streamlit.testing.v1 import AppTest

from SmartVoyage import app
from SmartVoyage.test.test_main import plan, reply

W, T, O = (app.agent_for_intent(i) for i in ("weather", "flight", "order"))


class WebTests(unittest.TestCase):
    def setUp(self):
        self.state = SimpleNamespace(messages=[], a2a_clients={}, agent_urls=app.AGENT_URLS,
                                     llm=RunnableLambda(lambda prompt: AIMessage(content="西湖")))
        stub = patch.object(app, "st", SimpleNamespace(session_state=self.state))
        stub.start()
        self.addCleanup(stub.stop)

    def test_previous_messages(self):
        self.state.messages = [{"role": "user", "content": "查上海天气"},
                               {"role": "assistant", "content": "哪天？"},
                               {"role": "user", "content": "明天"}]
        self.assertEqual(app.previous_messages(), "user: 查上海天气\nassistant: 哪天？")
        self.assertTrue(app.make_job(1, "weather", "上海明天")["task"].message["content"]["text"]
                        .endswith("User: 上海明天"))

    def test_lazy_client(self):
        with patch.object(app, "TaskClient") as ctor:
            self.assertIs(app.get_agent_client(W), app.get_agent_client(W))
            ctor.assert_called_once_with(app.AGENT_URLS[W])

    def test_local(self):
        with patch.object(app, "get_agent_client") as client, patch.object(app, "intent_agent") as recognize:
            recognize.return_value = ["attraction"], {"attraction": "杭州"}, ""
            self.assertEqual(app.generate_response("杭州"), ("西湖", []))
            recognize.return_value = ["weather"], {}, "哪天？"
            self.assertEqual(app.generate_response("天气"), ("哪天？", []))
            recognize.return_value = ["out_of_scope"], {}, "你好"
            self.assertEqual(app.generate_response("你好"), ("你好", []))
            client.assert_not_called()

    def test_parallel_and_order(self):
        # 要求两个请求都进入后才能返回，串行实现会超时。票务先返回。
        for weather in ("晴", "雨"):
            events = []
            ready = asyncio.Event()

            async def request(task):
                text = task.message["content"]["text"]
                if "已知前置信息" in text:
                    events.append(text)
                    # 模拟 5007 的决定。网页只负责传递天气，不能据此证明真实模型会判断条件。
                    return reply("模拟成功") if "weather：晴" in text else reply("条件未满足", TaskState.INPUT_REQUIRED)
                if text.endswith("查天气"):
                    events.append("天气开始")
                    await asyncio.wait_for(ready.wait(), 2)
                    events.append("天气结束")
                    return reply(weather)
                events.append("机票结束")
                ready.set()
                return reply("8张")

            self.state.a2a_clients = {name: SimpleNamespace(send_task_async=request) for name in [W, T, O]}
            queries = {"order": "晴天才订", "weather": "查天气", "flight": "查票"}
            with patch.object(app, "intent_agent", return_value=(list(queries), queries, "")):
                text, agents = app.generate_response("晴天才订")
            self.assertEqual(events[:3], ["天气开始", "机票结束", "天气结束"])
            self.assertEqual(len(events), 4)
            self.assertIn(f"- weather：{weather}\n- flight：8张", events[-1])
            self.assertEqual(agents, [W, T, O])
            decision = "模拟成功" if weather == "晴" else "条件未满足"
            self.assertEqual(text, f"{decision}\n\n{weather}\n\n8张")

    def test_failure_isolated(self):
        for result, expected in [(reply("数据库不可用", TaskState.FAILED), "DATABASE_UNAVAILABLE"),
                                 (reply("哪天？", TaskState.INPUT_REQUIRED), "哪天？"),
                                 (requests.ConnectionError("private"), "连接失败")]:
            weather = AsyncMock()
            if isinstance(result, Exception):
                weather.send_task_async.side_effect = result
            else:
                weather.send_task_async.return_value = result
            ticket, order = AsyncMock(), AsyncMock()
            ticket.send_task_async.return_value = reply("8张")
            self.state.a2a_clients = {W: weather, T: ticket, O: order}
            queries = {"weather": "查天气", "flight": "查票", "order": "晴天才订"}
            with patch.object(app, "intent_agent", return_value=(list(queries), queries, "")):
                text, agents = app.generate_response("条件订票")
            self.assertIn(expected, text)
            self.assertIn("8张", text)
            self.assertIn("跳过模拟订票", text)
            self.assertNotIn("private", text)
            self.assertEqual(agents, [W, T])
            order.send_task_async.assert_not_awaited()

    def test_stream(self):
        # 故意使第二个任务先返回。第一条预览必须早于整轮结束。
        views = []
        area = Mock()
        area.markdown.side_effect = views.append
        self.state.llm = Mock()
        prompts = {"weather": "北京天气", "flight": "查票"}

        async def weather(task, preview):
            await asyncio.sleep(0.01)
            self.assertIn("余票8张。", views)
            preview("晴。")
            return reply("晴。尾句")

        async def tickets(task, preview):
            preview("余票8张。")
            return reply("余票8张。")

        self.state.a2a_clients = {W: SimpleNamespace(stream_query=weather), T: SimpleNamespace(stream_query=tickets)}
        with patch.object(app.st, "empty", side_effect=[Mock(), area], create=True), patch.object(
                app, "intent_agent", return_value=(list(prompts), prompts, "")):
            response, agents = app.stream_pipeline("天气与票务")
        self.assertEqual(agents, [W, T])
        self.assertEqual(response, "晴。尾句\n\n余票8张。")
        self.assertEqual(views[-1], response)
        self.assertEqual(self.state.llm.mock_calls, [])

    @patch.object(app.subscriber,"get",return_value=[])
    def test_mode_selector(self,_orders):
        page = AppTest.from_file(app.__file__, default_timeout=45)
        page.session_state["token"] = "offline"
        with patch.object(app.subscriber, "request",side_effect=lambda path,*a,**kw: [] if path=="/quotes/pending" else {"session_id":"sid","run_id":"rid"}) as send, \
             patch.object(app.subscriber, "follow",return_value={"text":"完成","agents":[]}):
            page.run()
            for index,mode in enumerate((None,"vector","hybrid","rerank",None)):
                page.selectbox[0].select_index(index%4).run()
                page.chat_input[0].set_value("星桥园几点开门").run()
                self.assertFalse(page.exception)
                sent = [c for c in send.call_args_list if c.args[0]=="/runs"][-1]
                self.assertEqual(sent.kwargs.get("mode"),mode)
                if not mode:
                    self.assertNotIn("mode",sent.kwargs)

    @patch.object(app.subscriber,"get",return_value=[])
    def test_quote_buttons(self,_orders):
        page = AppTest.from_file(app.__file__,default_timeout=45)
        page.session_state["token"]="offline"
        pending=[dict(run_id="demo",session_id="sid",text="报价 5360 元",quote={"version":"v1"})]
        def request(path,token,**body):
            if path=="/quotes/pending":
                return pending
            self.assertEqual(path,"/runs/demo/decision")
            self.assertEqual(body,{"accept":False,"version":"v1"})
            pending.clear()
            return dict(text="未模拟预订",agents=[])
        with patch.object(app.subscriber,"request",side_effect=request):
            page.run()
            self.assertFalse(page.exception)
            self.assertTrue(page.button(key="yes_demo"))
            page.button(key="no_demo").click().run()
            self.assertFalse(page.exception)
            self.assertEqual(page.session_state["messages"][-1]["content"],"未模拟预订")

    def test_page(self):
        # 预置模型，避免读写密钥和访问真实模型。检查重跑、快捷按钮、清空。
        outputs = iter([plan({"weather": ""}, "哪天？"), plan({"attraction": "北京景点"}), "故宫"])
        model = RunnableLambda(lambda p: AIMessage(content=next(outputs)))
        page = AppTest.from_file(app.__file__, default_timeout=25)
        page.session_state["llm"] = model
        page.run()
        self.assertFalse(page.exception)
        page.chat_input[0].set_value("北京天气").run()
        self.assertFalse(page.exception)
        self.assertEqual([m["content"] for m in page.session_state["messages"]], ["北京天气", "哪天？"])
        page.button(key="example_推荐北京景点").click().run()
        self.assertFalse(page.exception)
        self.assertEqual(page.session_state["messages"][-1]["content"], "故宫")
        self.assertEqual(len(page.session_state["messages"]), 4)
        page.button[0].click().run()
        self.assertFalse(page.exception)
        self.assertEqual(page.session_state["messages"], [])
        self.assertIsNone(page.session_state["pending_processing"])
