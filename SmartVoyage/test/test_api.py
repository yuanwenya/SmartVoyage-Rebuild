"""E02 集成回归。使用独立的随机测试用户，结束后只清理这些用户创建的数据。"""
import json
import secrets
import unittest
from unittest.mock import patch, Mock
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from SmartVoyage.orders import repository
from SmartVoyage.workers import publisher, consumer
from uuid import uuid4

from fastapi.testclient import TestClient
from langchain_core.messages import AIMessage
from langchain_core.runnables import RunnableLambda
from SmartVoyage import main as cli
from SmartVoyage.api.main import app
from SmartVoyage.api import auth
from SmartVoyage.api.routes import runs
from SmartVoyage.services import chat, session
from SmartVoyage.services.storage import transaction, cache
from SmartVoyage.test.test_main import plan


class ApiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        repository.setup()

    def stock_fixture(self, count=1):
        code = "E08" + secrets.token_hex(6).upper()
        with transaction() as cur:
            cur.execute("INSERT INTO flight_tickets(departure_city,arrival_city,departure_time,arrival_time,"
                        "flight_number,cabin_type,total_seats,remaining_seats,price) "
                        "VALUES('北京','上海','2026-02-04 08:15:00','2026-02-04 10:30:00',"
                        "%s,'商务舱',%s,%s,2680.00)", (code,count,count))
            product_id = cur.lastrowid
        self.addCleanup(self.delete_product,product_id)
        return f"模拟预订 航班 2026-02-04 {code} 商务舱 1张",product_id

    def delete_product(self, product_id):
        with transaction() as cur:
            cur.execute("DELETE FROM flight_tickets WHERE id=%s", (product_id,))

    def test_order_expires_once(self):
        q, product_id = self.stock_fixture()
        rid, body = self.offer(q,self.a)
        confirmed = self.client.post("/runs/"+rid+"/decision",json=body,headers=self.a).json()
        oid = confirmed["order_id"]
        self.assertTrue(oid)
        with transaction() as cur:
            cur.execute("SELECT kind FROM sv_order_outbox WHERE order_id=%s", (oid,))
            self.assertEqual(cur.fetchall(),[{"kind":"reserved"}])
            cur.execute("UPDATE sv_orders SET expires_at=UTC_TIMESTAMP(6)-INTERVAL 1 SECOND WHERE id=%s",(oid,))
        publisher.scan_due()
        publisher.scan_due()
        with transaction() as cur:
            cur.execute("SELECT id FROM sv_order_outbox WHERE order_id=%s AND kind='expire'",(oid,))
            entries = cur.fetchall()
        self.assertEqual(len(entries),1)
        self.assertEqual(self.stock(product_id),0)
        self.assertTrue(consumer.handle(entries[0]["id"]))
        self.assertTrue(consumer.handle(entries[0]["id"]))
        self.assertEqual(self.stock(product_id),1)
        order = self.client.post("/orders/"+oid+"/cancel",headers=self.a).json()
        self.assertEqual(order["status"],"cancelled")
        self.assertEqual(self.stock(product_id),1)

    def paid_fixture(self):
        q,pid = self.stock_fixture()
        rid,body = self.offer(q,self.a)
        order = self.client.post("/runs/"+rid+"/decision",json=body,headers=self.a).json()
        self.assertTrue(order["order_id"])
        return order["order_id"],pid

    def test_payment_callback(self):
        from SmartVoyage.payments import service
        from SmartVoyage.payments.sandbox import Sandbox
        import os
        with patch.dict(os.environ,{"SV_SANDBOX_SECRET":"not-a-production-key"*3}):
            oid,pid = self.paid_fixture()
            pay = service.start(self.users[0],oid)
            provider = Sandbox()
            body,sig = provider.capture(pay["id"],pay["amount_cents"])
            self.assertEqual(len(list(service.reconcile(provider))),1)
            bad = json.loads(body)
            for change in ({"amount_cents":1},{"merchant":"other"},{"currency":"USD"}):
                data = json.dumps({**bad,**change}).encode()
                result = self.client.post("/payments/sandbox/webhook",content=data,
                                          headers={"X-Sandbox-Signature":provider.signature(data)})
                self.assertEqual(result.status_code,400)
            self.assertEqual(self.client.post("/payments/sandbox/webhook",content=body,
                                 headers={"X-Sandbox-Signature":"bad"}).status_code,400)
            for _ in range(2):
                result = self.client.post("/payments/sandbox/webhook",content=body,
                                          headers={"X-Sandbox-Signature":sig})
                self.assertEqual(result.json()["status"],"paid")
            self.assertEqual(self.client.get("/orders/"+oid,headers=self.a).json()["status"],"paid")
            self.assertEqual(self.stock(pid),0)
            self.assertFalse(list(service.reconcile(provider)))

    def test_late_callback_refund_retry(self):
        from SmartVoyage.payments import service
        from SmartVoyage.payments.sandbox import Sandbox
        import os
        with patch.dict(os.environ,{"SV_SANDBOX_SECRET":"not-a-production-key"*3}):
            oid,pid = self.paid_fixture()
            pay = service.start(self.users[0],oid)
            self.client.post("/orders/"+oid+"/cancel",headers=self.a)
            provider = Sandbox()
            body,sig = provider.capture(pay["id"],pay["amount_cents"])
            self.assertEqual(service.callback(body,sig,provider)["status"],"refund_pending")
            self.assertEqual(self.stock(pid),1)
            with patch.object(provider,"refund",side_effect=TimeoutError):
                self.assertTrue(service.refund_once(provider))
            with transaction() as cur:
                cur.execute("SELECT refund_attempts,status FROM sv_payments WHERE id=%s",(pay["id"],))
                self.assertEqual(cur.fetchone(),dict(refund_attempts=1,status="refund_pending"))
                cur.execute("UPDATE sv_payments SET retry_at=UTC_TIMESTAMP(6) WHERE id=%s",(pay["id"],))
            self.assertTrue(service.refund_once(provider))
            self.assertEqual(service.callback(body,sig,provider)["status"],"refunded")
            self.assertEqual(self.stock(pid),1)
            self.assertFalse(list(service.reconcile(provider)))

    def test_paid_order_refund(self):
        from SmartVoyage.payments import service
        from SmartVoyage.payments.sandbox import Sandbox
        import os
        with patch.dict(os.environ,{"SV_SANDBOX_SECRET":"not-a-production-key"*3}):
            oid,pid = self.paid_fixture()
            result = self.client.post("/orders/"+oid+"/sandbox/pay",headers=self.a)
            self.assertEqual(result.json()["status"],"paid")
            self.assertEqual(self.client.post("/orders/"+oid+"/cancel",headers=self.a).status_code,409)
            other = self.account(dict(self.data,username=self.prefix+"_b"))
            self.assertEqual(self.client.post("/orders/"+oid+"/refund",headers=other).status_code,404)
            for _ in range(2):
                self.assertEqual(self.client.post("/orders/"+oid+"/refund",headers=self.a).json()["status"],"refund_pending")
            # 供应商已退款但商户尚未保存：下一轮必须复用原退款号。
            provider = Sandbox()
            pay = service.start(self.users[0],oid)
            ref = provider.refund(pay["id"],pay["provider_id"],pay["amount_cents"])
            self.assertTrue(service.refund_once(provider))
            self.assertEqual(self.client.get("/orders",headers=self.a).json()[0]["refund_id"],ref)
            order = self.client.get("/orders/"+oid,headers=self.a).json()
            self.assertEqual(order["status"],"cancelled")
            self.assertEqual(self.stock(pid),1)

    def stock(self, product_id):
        with transaction() as cur:
            cur.execute("SELECT remaining_seats FROM flight_tickets WHERE id=%s", (product_id,))
            return cur.fetchone()["remaining_seats"]

    def offer(self, prompt, headers):
        response = self.client.post("/runs",json={"prompt":prompt},headers=headers)
        self.assertEqual(response.status_code,202)
        rid = response.json()["run_id"]
        pending = self.client.post("/quotes/pending",headers=headers).json()
        quote = next(row["quote"] for row in pending if row["run_id"]==rid)
        return rid,dict(version=quote["version"],accept=True)

    def setUp(self):
        self.prefix = "it_" + uuid4().hex
        self.client = TestClient(app, client=(self.prefix, 9000))
        self.addCleanup(self.client.close)
        self.users, self.tokens = [], []
        self.addCleanup(self.clean)
        self.data = dict(username=self.prefix, password=secrets.token_urlsafe(20))
        self.a = self.account(self.data)

    def account(self, data):
        signup = self.client.post("/auth/register", json=data)
        self.assertEqual(signup.status_code, 201)
        self.users.append(signup.json()["user_id"])
        return self.login(data)

    def login(self, data):
        r = self.client.post("/auth/login", json=data)
        self.assertEqual(r.status_code, 200)
        token = r.json()["access_token"]
        self.tokens.append(auth.token_key(token))
        return {"Authorization": "Bearer " + token}

    def clean(self):
        keys = self.tokens + ["sv:limit:" + name + ":" + self.prefix for name in ("register", "login")]
        with transaction() as cur:
            for uid in self.users:
                for table in ("sv_order_requests","sv_reservations","sv_order_items"):
                    cur.execute(f"DELETE c FROM {table} c JOIN sv_orders o ON o.id=c.order_id WHERE o.user_id=%s", (uid,))
                cur.execute("DELETE FROM sv_orders WHERE user_id=%s", (uid,))
                keys.extend(["sv:limit:run:" + uid, "sv:limit:session:" + uid])
                cur.execute("DELETE m FROM sv_messages m JOIN sv_runs r ON m.run_id=r.id "
                            "JOIN sv_sessions s ON r.session_id=s.id WHERE s.user_id=%s", (uid,))
                cur.execute("DELETE r FROM sv_runs r JOIN sv_sessions s ON r.session_id=s.id WHERE s.user_id=%s", (uid,))
                cur.execute("DELETE FROM sv_sessions WHERE user_id=%s", (uid,))
                cur.execute("DELETE FROM sv_users WHERE id=%s", (uid,))
        cache.delete(*keys)

    def ask(self, prompt="杭州景点", **kw):
        r = self.client.post("/runs", json=dict(prompt=prompt, **kw), headers=self.a)
        self.assertEqual(r.status_code, 202)
        self.assertEqual(r.json()["status"], "queued")
        result = self.client.get(r.headers["location"], headers=self.a).json()
        self.assertEqual(result["run_id"], r.json()["run_id"])
        return result

    def test_quote(self):
        q, product_id = self.stock_fixture()
        other = self.account(dict(self.data,username=self.prefix+"_b"))
        rid, body = self.offer(q,self.a)
        path = "/runs/"+rid+"/decision"
        r = self.client.get("/runs/"+rid,headers=self.a).json()
        self.assertEqual(r["status"],"running")
        with patch.object(session,"get_run",side_effect=[{"status":"queued"},r]):
            self.assertIn("event: quote",self.client.get("/runs/"+rid+"/events",headers=self.a).text)
        self.assertEqual(self.client.post(path,json=body,headers=other).status_code,404)
        self.assertEqual(self.client.post(path,json=dict(body,version=str(uuid4())),headers=self.a).status_code,409)
        self.assertEqual(self.client.post(path,json=dict(body,price=1),headers=self.a).status_code,422)
        self.assertEqual(self.stock(product_id),1)
        first = self.client.post(path,json=body,headers=self.a).json()
        again = self.client.post(path,json=body,headers=self.a).json()
        oid = first["order_id"]
        self.assertTrue(oid)
        self.assertEqual(first["status"],"completed")
        self.assertEqual(again["order_id"],oid)
        self.assertEqual(self.stock(product_id),0)
        order_path = "/orders/"+oid
        self.assertEqual(self.client.get(order_path,headers=other).status_code,404)
        self.assertEqual(self.client.post(order_path+"/cancel",headers=other).status_code,404)
        self.assertEqual(self.client.get(order_path,headers=self.a).json()["total"],2680.0)
        for _ in range(2):
            self.assertEqual(self.client.post(order_path+"/cancel",headers=self.a).json()["status"],"cancelled")
            self.assertEqual(self.stock(product_id),1)

    def test_last_ticket(self):
        q, product_id = self.stock_fixture()
        other = self.account(dict(self.data,username=self.prefix+"_b"))
        offers = [(headers,*self.offer(q,headers)) for headers in (self.a,other)]
        barrier = Barrier(2)

        def confirm(offer):
            headers,rid,body = offer
            barrier.wait(timeout=10)
            with TestClient(app) as client:
                return client.post("/runs/"+rid+"/decision",json=body,headers=headers).json()

        with ThreadPoolExecutor(2) as pool:
            first, second = pool.map(confirm,offers)
        self.assertEqual({first["status"],second["status"]},{"completed","input_required"})
        self.assertEqual(sum(bool(row["order_id"]) for row in (first,second)),1)
        self.assertEqual(self.stock(product_id),0)

    def test_reserve_rollback(self):
        q, product_id = self.stock_fixture()
        rid, body = self.offer(q,self.a)
        original = repository.insert

        def fail_after_insert(*args):
            original(*args)
            raise RuntimeError("after all writes")

        with patch.object(repository,"insert",side_effect=fail_after_insert):
            result = self.client.post("/runs/"+rid+"/decision",json=body,headers=self.a).json()
        self.assertEqual(result["status"],"failed")
        self.assertIsNone(result["order_id"])
        self.assertEqual(self.stock(product_id),1)
        with transaction() as cur:
            cur.execute("SELECT id FROM sv_orders WHERE run_id=%s",(rid,))
            self.assertIsNone(cur.fetchone())
            cur.execute("SELECT e.id FROM sv_order_outbox e JOIN sv_orders o ON o.id=e.order_id "
                        "WHERE o.run_id=%s",(rid,))
            self.assertIsNone(cur.fetchone())

    def test_quote_limits(self):
        from SmartVoyage.orders import quotes
        q = "模拟预订 航班 2026-02-04 CA1521 商务舱 2张"
        with patch.object(quotes,"order_flight") as tool:
            for extra in (" 总价不超过5000元"," 仅晴天"," 不要订"):
                self.assertEqual(self.ask(q+extra)["status"],"input_required")
            r = self.ask(q)
            snap = self.client.post("/quotes/pending",headers=self.a).json()[0]["quote"]
            data = dict(version=snap["version"],accept=False)
            res = self.client.post("/runs/"+r["run_id"]+"/decision",headers=self.a,json=data)
            self.assertIn("拒绝",res.json()["text"])
            data["accept"]=True
            with patch.object(quotes,"product",return_value={}):
                with self.assertRaisesRegex(ValueError,"变化"):
                    quotes.settle(snap,snap["owner"],data)
            snap["expires"]="2000-01-01T00:00:00+00:00"
            with self.assertRaisesRegex(ValueError,"过期"):
                quotes.settle(snap,snap["owner"],data)
            tool.assert_not_called()

    def test_modes(self):
        with patch.object(chat, "chat", return_value=chat.Answer("完成", [])) as fn:
            for value in (None, "vector", "hybrid", "rerank"):
                self.ask(**({"mode":value} if value else {}))
                self.assertEqual(fn.call_args.kwargs["mode"], value or "rerank")
            r = self.client.post("/runs",json={"prompt":"景点","mode":"oops"},headers=self.a)
            self.assertEqual(r.status_code,422)
            self.assertEqual(fn.call_count,4)

    def test_events(self):
        def answer(*args, preview, **kwargs):
            preview(0, "晴。")
            preview(0, "晴。微风。")
            return chat.Answer("晴。微风。", [])
        with patch.object(chat, "chat", side_effect=answer) as fn:
            path = "/runs/" + self.ask()["run_id"] + "/events"
            self.assertEqual(self.client.get(path).status_code, 401)
            other = self.account(dict(self.data, username=self.prefix+"b"))
            self.assertEqual(self.client.get(path, headers=other).status_code, 404)
            response = self.client.get(path, headers=self.a)
            lines = response.text.splitlines()
            self.assertEqual([l[7:] for l in lines if l.startswith("event: ")],
                             ["status","status","preview","preview","result","done"])
            ids = [l[4:] for l in lines if l.startswith("id: ")]
            def resume(index):
                return self.client.get(path, headers={**self.a,"Last-Event-ID":ids[index]})
            self.assertEqual([l[4:] for l in resume(2).text.splitlines() if l.startswith("id: ")], ids[3:])
            self.assertEqual(resume(-1).status_code,204)
            self.assertEqual(fn.call_count,1)

    def test_failed_event(self):
        with patch.object(chat, "chat", side_effect=TimeoutError("private")):
            path = "/runs/" + self.ask()["run_id"] + "/events"
        response = self.client.get(path, headers=self.a)
        self.assertIn("event: failed", response.text)
        self.assertNotIn("private", response.text)

    def test_health_and_validation(self):
        self.assertEqual(self.client.get("/health").json()["service"], "SmartVoyage")
        for data in [{}, {"prompt":" "}, {"prompt":"x","history":[]}, {"prompt":"x","user_id":"y"}]:
            self.assertEqual(self.client.post("/runs", json=data, headers=self.a).status_code, 422)
        self.assertEqual(self.client.get("/runs/bad", headers=self.a).status_code, 422)
        self.assertEqual(self.client.get(f"/runs/{uuid4()}", headers=self.a).status_code, 404)
        self.assertEqual(self.client.get("/sessions").status_code, 401)
        bad = self.client.post("/auth/login", json=dict(self.data, password="123abc"))
        self.assertNotIn("123abc", bad.text)
        self.assertEqual(self.client.post("/auth/login", json=dict(self.data,password="badpassword123")).status_code,401)

    def test_same_as_cli(self):
        outputs = [plan({"attraction":"杭州景点"}), "西湖"] * 2
        llm = RunnableLambda(lambda p: AIMessage(content=outputs.pop(0)))
        with patch.multiple(cli, llm=llm, messages=[], agent_network=Mock()):
            expected = cli.route("杭州景点")
        with patch.object(chat, "create_model", return_value=llm):
            result = self.ask()
        self.assertEqual(result["text"], expected)
        self.assertEqual(result["status"], "completed")
        self.assertFalse(outputs)

    def test_timeout_and_history(self):
        with patch.object(chat,"create_model",side_effect=TimeoutError("private")):
            result = self.ask()
        self.assertEqual(result["status"],"failed")
        self.assertNotIn("private",result["text"])
        with patch.object(chat,"chat",return_value=chat.Answer("哪天",[],"input_required")) as fn:
            first = self.ask("天气")
            self.assertEqual(first["status"],"input_required")
            self.ask("明天",session_id=first["session_id"])
            self.assertEqual(fn.call_args.args[1],"user: 天气\nassistant: 哪天")

    def test_capacity(self):
        with patch.object(runs.slots,"acquire",return_value=False):
            self.assertEqual(self.client.post("/runs",json={"prompt":"x"},headers=self.a).status_code,429)
        cache.set("sv:limit:run:"+self.users[0],10,ex=60)
        self.assertEqual(self.client.post("/runs",json={"prompt":"x"},headers=self.a).status_code,429)

    def test_isolation_and_persistence(self):
        b = self.account(dict(self.data, username=self.prefix+"b"))
        sid = self.client.post("/sessions",json={"title":"北京"},headers=self.a).json()["session_id"]
        with patch.object(chat,"chat",return_value=chat.Answer("晴",["WeatherQueryAssistant"])):
            result = self.ask("北京天气",session_id=sid)
        url = "/sessions/"+sid+"/messages"
        self.assertEqual(self.client.get(url,headers=b).status_code,404)
        self.assertEqual(self.client.get("/runs/"+result["run_id"],headers=b).status_code,404)
        self.assertEqual(self.client.post("/runs",json={"prompt":"x","session_id":sid},headers=b).status_code,404)
        self.assertEqual(self.client.get("/sessions",headers=b).json(),[])
        self.assertEqual(self.client.post("/auth/logout",headers=self.a).status_code,204)
        self.assertEqual(self.client.get(url,headers=self.a).status_code,401)
        a = self.login(self.data)
        cache.expire(self.tokens[-1],0)
        self.assertEqual(self.client.get(url,headers=a).status_code,401)
        cache.delete(*self.tokens)
        a = self.login(self.data)
        self.assertEqual([m["content"] for m in self.client.get(url,headers=a).json()],["北京天气","晴"])

    def test_rail_cache_and_reader(self):
        from SmartVoyage.mcp_server import mcp_ticket_server as tickets
        from SmartVoyage.mcp_server.mcp_weather_server import WeatherService
        from SmartVoyage.query_data.realtime_train_service import RealtimeTrainTicketService
        from SmartVoyage.query_data.query1 import TicketService
        self.assertEqual(json.loads(TicketService().execute_query("SELECT * FROM sv_users LIMIT 0"))["errno"],1142)
        self.assertEqual(json.loads(WeatherService()._read("SELECT * FROM sv_users LIMIT 0",()))["errno"],1142)
        self.assertEqual(json.loads(tickets.query_tickets("SELECT * FROM flight_tickets WHERE flight_number='??'"))["status"],"error")
        args=("测试甲站","测试乙站","2030-01-01","")
        import hashlib
        key="sv:rail:"+hashlib.sha256(json.dumps(args).encode()).hexdigest()
        self.addCleanup(cache.delete,key)
        cache.delete(key)
        with patch.object(RealtimeTrainTicketService,'query',return_value='{"status":"success","data":[1]}') as query:
            tickets.query_realtime_tickets(*args)
            tickets.query_realtime_tickets(*args)
            self.assertEqual(query.call_count,1)
            self.assertTrue(0<cache.ttl(key)<=30)
            cache.expire(key,0)
            tickets.query_realtime_tickets(*args)
            self.assertEqual(query.call_count,2)
