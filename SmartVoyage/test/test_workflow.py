import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import Mock, AsyncMock, patch

from langgraph.checkpoint.sqlite import SqliteSaver
from SmartVoyage.workflow import graph
from SmartVoyage.workflow.nodes import Nodes
from SmartVoyage.test.test_main import reply


class Checkpoints(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        db = patch.object(graph, "DB", Path(temp.name) / "check.sqlite")
        db.start()
        self.addCleanup(db.stop)
        self.client = Mock()
        self.send = self.client.send_task_async = AsyncMock(return_value=reply("晴"))
        self.plan = Mock()
        self.nodes = Nodes(None, lambda _: self.client, planner=self.plan)
        self.key = "a:run"
        self.config = {"configurable": {"thread_id": self.key}}

    def pause(self, intents, node):
        self.plan.return_value = (intents, {i:i for i in intents}, "")
        with SqliteSaver.from_conn_string(str(graph.DB)) as saver:
            flow = graph.build(self.nodes, saver, [node])
            flow.invoke({"prompt":"示例","previous":""}, self.config, durability="sync")
            return flow.get_state(self.config).next

    def test_resume_queries(self):
        self.assertEqual(self.pause(["weather","flight"],"query"), ("collect",))
        self.assertEqual(self.send.await_count,2)
        with self.assertRaises(RuntimeError):
            graph.run(self.nodes, None, "b:run", True)
        state = graph.run(self.nodes,None,self.key,True)
        self.assertEqual(state["text"],"晴\n\n晴")
        self.assertEqual(graph.run(self.nodes,None,self.key,True)["status"],"completed")
        self.plan.assert_called_once()
        self.assertEqual(self.send.await_count,2)
        graph.discard(self.key)
        with self.assertRaises(RuntimeError):
            graph.run(self.nodes,None,self.key,True)

    def test_order_unsafe(self):
        self.assertEqual(self.pause(["order"],"collect"), ("order",))
        with self.assertRaises(RuntimeError):
            graph.run(self.nodes,None,self.key,True)
        self.send.assert_not_awaited()

    def test_order_receipt(self):
        self.assertEqual(self.pause(["order"],"order"), ("finish",))
        self.assertEqual(graph.run(self.nodes,None,self.key,True)["text"],"晴")
        self.send.assert_awaited_once()

    def test_follow(self):
        self.plan.return_value = (["weather"],{"weather":""},"哪天？")
        self.assertEqual(graph.run(self.nodes,{"prompt":"天气","previous":""},self.key)["status"],"input_required")
        self.send.assert_not_awaited()

    def test_slow_attraction(self):
        import asyncio
        from langchain_core.runnables import RunnableLambda
        from SmartVoyage.services import chat

        async def stalled(_):
            await asyncio.sleep(5)
            raise AssertionError("应提前超时")

        self.plan.return_value = (["weather", "attraction"], {"weather":"天气", "attraction":"景点"}, "")
        nodes = Nodes(RunnableLambda(stalled),lambda _:self.client,preview=Mock(),planner=self.plan)
        self.client.stream_query = AsyncMock(return_value=reply("晴"))
        with patch.dict(chat.MODEL_OPTIONS,timeout=0.05):
            state = graph.run(nodes,{"prompt":"天气和景点","previous":""},self.key)
        self.assertEqual(state["status"],"partial")
        self.assertIn("晴",state["text"])
        self.assertIn("超时",state["text"])
