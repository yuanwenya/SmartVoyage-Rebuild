import unittest
from unittest.mock import patch, Mock
from tempfile import TemporaryDirectory
from pathlib import Path
from langchain_core.messages import AIMessage
from langchain_core.runnables import RunnableLambda
from langgraph.checkpoint.sqlite import SqliteSaver
from SmartVoyage.workflow import graph
from SmartVoyage.knowledge.ingest import chunks
from SmartVoyage.knowledge.client import needs_sources
from SmartVoyage.knowledge.index import build


class KnowledgeTests(unittest.TestCase):
    def setUp(self):
        self.q = "星桥园几点开门"
        self.inputs = {"prompt": self.q, "previous": ""}
        self.called = Mock(return_value=AIMessage(content="09:00 [1]"))
        self.nodes = graph.Nodes(RunnableLambda(lambda p:self.called(p)), None,
            planner=lambda q:(["attraction"], {"attraction":q}, ""))

    def test_chunk(self):
        self.assertTrue(needs_sources(self.q))
        self.assertFalse(needs_sources("推荐杭州景点"))
        self.assertTrue(all(len(r["text"]) <= 8 for r in chunks(size=8)))

    @patch("SmartVoyage.workflow.nodes.lookup")
    def test_evidence(self, lookup):
        lookup.return_value = chunks()[:1]
        r = graph.run(self.nodes, self.inputs)
        self.assertIn("star.json",r["text"])
        self.assertIn("09:00",str(self.called.call_args))
        self.assertIn("每周一",r["text"])

    @patch("SmartVoyage.workflow.nodes.lookup",return_value=[])
    def test_not_found(self, lookup):
        r = graph.run(self.nodes, self.inputs)
        self.assertEqual(r["status"], "input_required")
        self.called.assert_not_called()

    @patch("SmartVoyage.workflow.nodes.lookup",side_effect=TimeoutError)
    def test_unavailable(self, lookup):
        self.assertEqual(graph.run(self.nodes,self.inputs)["status"],"failed")
        self.called.assert_not_called()

    @patch("SmartVoyage.workflow.nodes.lookup")
    def test_expired_on_resume(self, lookup):
        lookup.side_effect=[chunks()[:1],[]]
        with TemporaryDirectory() as d, patch.object(graph,"DB",Path(d)/"wf.db"):
            config={"configurable":{"thread_id":"test"}}
            with SqliteSaver.from_conn_string(str(graph.DB)) as saver:
                g=graph.build(self.nodes,saver,["retrieve"])
                g.invoke({**self.inputs,"mode":"vector"},config,durability="sync")
                self.assertEqual(g.get_state(config).next,("attraction",))
            r=graph.run(self.nodes,None,"test",True)
            self.assertEqual(r["status"],"input_required")
            self.assertEqual([c.kwargs["mode"] for c in lookup.call_args_list], ["vector","vector"])
            self.called.assert_not_called()

    @patch("SmartVoyage.knowledge.index.embed",side_effect=TimeoutError)
    def test_build_failure(self, embed):
        with TemporaryDirectory() as d:
            a=Path(d)/"active.json"
            a.write_text('{"digest":"old"}')
            with self.assertRaises(TimeoutError):
                build(active=a)
            self.assertEqual(a.read_text(),'{"digest":"old"}')
