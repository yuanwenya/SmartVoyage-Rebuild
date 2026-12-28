import unittest
from unittest.mock import patch
from datetime import date, datetime
from decimal import Decimal
from SmartVoyage.knowledge.ranking import bm25, rrf, rerank
from SmartVoyage.knowledge.ingest import chunks
from SmartVoyage.workflow import graph
from SmartVoyage.workflow.trip import parse


class TripTests(unittest.TestCase):
    def test_rank(self):
        a,b,c = chunks()[:3]
        self.assertEqual(bm25("观星台",[a,b,c])[0], c)
        self.assertEqual(rrf([a,b],[b,c]), [b,a,c])
        self.assertEqual(rerank("星桥园预约",[a,b,c])[0],b)

    def setUp(self):
        self.data = dict(origin="北京",city="上海",place="星桥园",start="2026-02-04",days=2,budget=3000.01)
        self.nodes = graph.Nodes(None,None,planner=lambda q:(["itinerary"],{"itinerary":self.data},""))
        self.inputs = dict(prompt="行程",previous="")
        self.ticket = dict(code="CA1521",id=1,src="flight_tickets",seat="商务舱",price=Decimal("2680"),
                           departure_time=datetime(2026,2,4,8),arrival_time=datetime(2026,2,4,11))

    def test_bad(self):
        for change in [dict(days=8),dict(budget="NaN"),dict(budget=-3),dict(start="bad")]:
            with self.assertRaises(ValueError):
                parse({**self.data,**change})

    @patch("SmartVoyage.workflow.trip.lookup",return_value=chunks()[:3])
    @patch("SmartVoyage.workflow.trip.facts")
    def test_trip(self,facts,lookup):
        facts.return_value = ({date(2026,2,4):"大雨"},self.ticket)
        r = graph.run(self.nodes,self.inputs)
        self.assertEqual(r["status"],"completed")
        for text in ("室内","2840.01 元","160.00 元","flight_tickets","star.json","CA1521"):
            self.assertIn(text,r["text"])
        self.data["budget"]=500
        self.assertIn("超预算",graph.run(self.nodes,self.inputs)["text"])

    @patch("SmartVoyage.workflow.trip.lookup",return_value=chunks()[:3])
    @patch("SmartVoyage.workflow.trip.facts",return_value=({},None))
    def test_unknown(self,*args):
        self.data["start"]="2026-12-28"
        r = graph.run(self.nodes,self.inputs)
        self.assertIn("交通费待核实",r["text"])
        self.assertIn("周一闭园",r["text"])

    @patch("SmartVoyage.workflow.trip.lookup",return_value=[])
    def test_no_sources(self,*args):
        self.assertEqual(graph.run(self.nodes,self.inputs)["status"],"input_required")
